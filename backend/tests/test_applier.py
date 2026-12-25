import json

import pytest
from app.applier import Applier
from app.errors import ApprovalRequiredError, StaleWorkflowError, VerificationMismatchError
from app.models.replay import AnalyzeRequest, ApprovalRequest, RepairRunRequest
from app.sources.file_source import FileSource


def _prepare(service, workflow_id="wf_recruitment", write_mode="A"):
    service.analyze(AnalyzeRequest(workflow_id=workflow_id))
    run = service.start_repair_run(RepairRunRequest(workflow_id=workflow_id))
    service.execute_repair_run(run.run_id)
    if service.store.latest_validator_run() is None:
        service.run_validator(workflow_id)
    pr = service.create_pull_request(workflow_id, run.run_id)
    approval = service.approve_pull_request(
        pr.pr_id, ApprovalRequest(approved_by="reviewer", write_mode=write_mode)
    )
    return pr, approval


def test_apply_requires_approval_record(service):
    with pytest.raises(ApprovalRequiredError):
        service.apply_patch("ap_does_not_exist")


def test_mode_a_creates_inactive_copy_and_keeps_original(service, settings):
    original_path = settings.workflows_dir / "recruitment.json"
    before = json.loads(original_path.read_text(encoding="utf-8"))
    pr, approval = _prepare(service)
    result = service.apply_patch(approval.approval_id, mode="A")
    assert result.mode == "A"
    assert result.verified is True
    assert result.active is False
    assert result.target_name == "[EntropyAI v2] Recruitment Screening"
    assert result.target_workflow_id != "wf_recruitment"

    after = json.loads(original_path.read_text(encoding="utf-8"))
    assert after == before

    created_path = settings.created_dir / f"{result.target_workflow_id}.json"
    created = json.loads(created_path.read_text(encoding="utf-8"))
    assert created["active"] is False
    names = [node["name"] for node in created["nodes"]]
    assert "Summary B" not in names
    assert "Skills+Fit" in names
    assert "Summary A" in names
    assert service.get_pull_request(pr.pr_id).status == "APPLIED"

    audit = service.list_audit("wf_recruitment")
    assert any(entry.action == "approve" for entry in audit)
    assert any(entry.action == "apply" and entry.result == "APPLIED" for entry in audit)


def test_applier_never_sets_active_true_on_inactive_workflow(service, settings):
    pr, approval = _prepare(service, write_mode="B")
    result = service.apply_patch(approval.approval_id, mode="B")
    assert result.mode == "B"
    assert result.active is False
    stored = json.loads((settings.workflows_dir / "recruitment.json").read_text(encoding="utf-8"))
    assert stored["active"] is False
    names = [node["name"] for node in stored["nodes"]]
    assert "Skills+Fit" in names and "Summary B" not in names


def test_mode_a_never_activates_even_if_original_is_active(service, settings):
    path = settings.workflows_dir / "recruitment.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["active"] = True
    path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")
    pr, approval = _prepare(service, write_mode="A")
    result = service.apply_patch(approval.approval_id, mode="A")
    assert result.active is False
    created = json.loads(
        (settings.created_dir / f"{result.target_workflow_id}.json").read_text(encoding="utf-8")
    )
    assert created["active"] is False


def test_stale_workflow_aborts_write(service, settings):
    pr, approval = _prepare(service)
    path = settings.workflows_dir / "recruitment.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["versionId"] = "v2-edited-by-colleague"
    path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")
    created_before = list(settings.created_dir.glob("*.json"))
    with pytest.raises(StaleWorkflowError) as excinfo:
        service.apply_patch(approval.approval_id, mode="A")
    assert excinfo.value.code == "STALE_WORKFLOW"
    assert list(settings.created_dir.glob("*.json")) == created_before
    assert service.get_pull_request(pr.pr_id).status == "ABORTED_STALE"
    audit = service.list_audit("wf_recruitment")
    assert any(entry.action == "apply" and entry.result == "ABORTED_STALE" for entry in audit)


class TamperingSource(FileSource):
    """Simulates a write that comes back different from what was sent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tamper = False

    def create_workflow(self, body: dict) -> str:
        new_id = super().create_workflow(body)
        self.tamper = True
        return new_id

    def get_workflow(self, workflow_id: str) -> dict:
        workflow = super().get_workflow(workflow_id)
        if self.tamper and workflow_id != "wf_recruitment":
            workflow["name"] = workflow["name"] + " (changed on the server)"
        return workflow


def test_hash_mismatch_rolls_back(service, settings):
    pr, approval = _prepare(service)
    tampering = TamperingSource(settings.workflows_dir, settings.created_dir)
    applier = Applier(tampering, service.store, settings)
    with pytest.raises(VerificationMismatchError) as excinfo:
        applier.apply(approval.approval_id, mode="A")
    assert excinfo.value.code == "VERIFICATION_MISMATCH"
    # The created copy was removed during rollback.
    assert list(settings.created_dir.glob("*.json")) == []
    assert service.get_pull_request(pr.pr_id).status == "ROLLED_BACK"
    audit = service.list_audit("wf_recruitment")
    assert any(entry.action == "rollback" and entry.result == "ROLLED_BACK" for entry in audit)
