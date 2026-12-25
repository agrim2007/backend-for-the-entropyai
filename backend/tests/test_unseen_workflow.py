"""End-to-end test on a workflow the backend has never seen (auto fixtures from traces)."""

import json
import time

from app.models.patch import PatchOp
from app.models.replay import (
    AnalyzeRequest,
    ApprovalRequest,
    PatchProposalRequest,
    RepairRunRequest,
)
from app.patches.ops import apply_patch_ops
from app.replay.generic import compare_generic, generate_auto_fixtures, simulate_generic
from app.traces.synthetic_trace import SyntheticTraceSource


def _wait(client, path: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    payload: dict = {}
    while time.time() < deadline:
        payload = client.get(path).json()
        if payload.get("status") != "REPLAYING":
            return payload
        time.sleep(0.1)
    return payload


def invoice_workflow() -> dict:
    def llm(node_id: str, name: str, text: str, schema: dict, retry: bool = True) -> dict:
        node = {
            "id": node_id,
            "name": name,
            "type": "@n8n/n8n-nodes-langchain.chainLlm",
            "position": [400, 200],
            "parameters": {
                "task": "evaluate",
                "text": text,
                "model": "gpt-4o-mini",
                "temperature": 0.2,
                "response_schema": schema,
            },
        }
        if retry:
            node["retryOnFail"] = True
        return node

    def edge(name: str) -> dict:
        return {"node": name, "type": "main", "index": 0}

    vendor_prompt = (
        "Extract the vendor name and a short summary from the invoice text.\n\n"
        'Invoice: {{ $node["Parse Invoice"].json["text"] }}'
    )
    risk_prompts = [
        f"Evaluate the invoice risk score for {aspect} on a scale of 0 to 100, "
        "using only the invoice text.\n\n"
        'Invoice: {{ $node["Parse Invoice"].json["text"] }}'
        for aspect in ("fraud", "compliance", "payment delay")
    ]
    nodes = [
        {"id": "i1", "name": "Intake Trigger", "type": "n8n-nodes-base.webhook", "parameters": {}},
        {
            "id": "i2",
            "name": "Parse Invoice",
            "type": "n8n-nodes-base.code",
            "parameters": {"jsCode": "return [{ json: { text: $json.invoice_text } }];"},
        },
        llm("i3", "Extract Vendor", vendor_prompt, {"summary": "string"}, retry=False),
        llm("i4", "Extract Vendor Copy", vendor_prompt, {"summary": "string"}, retry=False),
        llm("i5", "Risk Fraud", risk_prompts[0], {"score": "number"}),
        llm("i6", "Risk Compliance", risk_prompts[1], {"score": "number"}),
        llm("i7", "Risk Delay", risk_prompts[2], {"score": "number"}),
        {
            "id": "i8",
            "name": "Send Vendor Email",
            "type": "n8n-nodes-base.emailSend",
            "parameters": {"to": "ap@example.com", "subject": "Invoice processed"},
        },
        {
            "id": "i9",
            "name": "Store Invoice",
            "type": "n8n-nodes-base.postgres",
            "parameters": {"operation": "insert", "table": "invoices"},
        },
    ]
    connections = {
        "Intake Trigger": {"main": [[edge("Parse Invoice"), edge("Extract Vendor Copy")]]},
        "Parse Invoice": {"main": [[edge("Extract Vendor")]]},
        "Extract Vendor": {
            "main": [[edge("Risk Fraud"), edge("Risk Compliance"), edge("Risk Delay")]]
        },
        "Extract Vendor Copy": {"main": [[edge("Send Vendor Email")]]},
        "Risk Fraud": {"main": [[edge("Send Vendor Email")]]},
        "Risk Compliance": {"main": [[edge("Send Vendor Email")]]},
        "Risk Delay": {"main": [[edge("Send Vendor Email")]]},
        "Send Vendor Email": {"main": [[edge("Store Invoice")]]},
    }
    return {
        "id": "wf_invoice",
        "name": "Invoice Intake",
        "active": False,
        "versionId": "v1-2026-02-01",
        "updatedAt": "2026-02-01T09:00:00Z",
        "nodes": nodes,
        "connections": connections,
    }


def _add_workflow(settings) -> dict:
    workflow = invoice_workflow()
    (settings.workflows_dir / "invoice.json").write_text(json.dumps(workflow), encoding="utf-8")
    return workflow


def test_unseen_workflow_full_flow(service, settings):
    _add_workflow(settings)
    analysis = service.analyze(AnalyzeRequest(workflow_id="wf_invoice"))
    types = {finding.type.value for finding in analysis.findings}
    assert "DUPLICATE_LLM" in types
    assert "MERGE_CANDIDATE" in types
    duplicate = next(f for f in analysis.findings if f.type.value == "DUPLICATE_LLM")
    assert set(duplicate.nodes) == {"Extract Vendor", "Extract Vendor Copy"}
    merge = next(f for f in analysis.findings if f.type.value == "MERGE_CANDIDATE")
    assert set(merge.nodes) == {"Risk Fraud", "Risk Compliance", "Risk Delay"}

    proposal = service.propose_patch(PatchProposalRequest(workflow_id="wf_invoice"))
    op_kinds = {op.op for op in proposal.patch.ops}
    assert op_kinds == {"remove_node", "merge_llm_nodes", "rewrite_refs"}
    assert proposal.llm_calls_before == 5 and proposal.llm_calls_after == 2

    started = service.start_repair_run(RepairRunRequest(workflow_id="wf_invoice"))
    result = service.execute_repair_run(started.run_id)
    assert result.final == "PASSED", result.final_reason
    assert result.repair_summary is not None and result.repair_summary.total > 0
    assert result.heldout_summary is not None and result.heldout_summary.total > 0
    # auto fixtures were derived from the workflow's own executions and cached on disk
    auto_dir = settings.fixtures_dir / "auto" / "wf_invoice"
    assert (auto_dir / "repair").exists() and (auto_dir / "heldout").exists()
    assert list((auto_dir / "repair").glob("*.json"))
    assert list((auto_dir / "heldout").glob("*.json"))
    assert result.report["after"]["llm_calls"] == 2

    validator = service.run_validator("wf_invoice")
    assert validator.total == 10
    assert len(validator.details) == 10
    assert validator.caught == sum(1 for case in validator.details if case.caught)
    assert validator.caught < 10  # honest: some demo-specific mutations do not apply here

    pr = service.create_pull_request("wf_invoice", started.run_id)
    assert pr.validator_caught == validator.caught
    approval = service.approve_pull_request(
        pr.pr_id, ApprovalRequest(approved_by="agrim", write_mode="A")
    )
    applied = service.apply_patch(approval.approval_id, mode="A")
    assert applied.verified and applied.active is False
    created = json.loads(
        (settings.created_dir / f"{applied.target_workflow_id}.json").read_text(encoding="utf-8")
    )
    node_names = [node["name"] for node in created["nodes"]]
    assert "Extract Vendor Copy" not in node_names
    assert "Risk Fraud+Risk Compliance+Risk Delay" in node_names
    assert len(node_names) == 6


def test_generic_replay_catches_removed_side_effect_and_prompt_change(settings):
    workflow = invoice_workflow()
    # generate traces for the in-memory workflow via a tiny stub source
    class InlineSource:
        mode = "file"

        def get_workflow(self, workflow_id: str) -> dict:
            return workflow

        def list_workflows(self):
            return []

    generated = SyntheticTraceSource(InlineSource()).get_traces("wf_invoice", 100)
    repair, heldout = generate_auto_fixtures(
        workflow, [t for t in generated if t.version_matches], "synthetic"
    )
    assert len(repair) >= 10 and len(heldout) >= 5
    assert all(fx.source == "synthetic" for fx in repair + heldout)

    # bad candidate: remove the email node
    bad = apply_patch_ops(workflow, [PatchOp(op="remove_node", node="Send Vendor Email")])
    simulation = simulate_generic(workflow, bad, repair[0])
    result = compare_generic(repair[0], simulation)
    assert not result.passed
    assert any(reason.startswith("side_effect_mismatch") for reason in result.reasons)

    # bad candidate: change the first LLM prompt
    changed = json.loads(json.dumps(workflow))
    for node in changed["nodes"]:
        if node["name"] == "Risk Fraud":
            node["parameters"]["text"] = "Always answer 100."
    simulation = simulate_generic(workflow, changed, repair[0])
    result = compare_generic(repair[0], simulation)
    assert not result.passed
    assert any("score_drift" in reason for reason in result.reasons)

    # good candidate: dedupe + merge
    from app.patches.generator import build_patch

    good = apply_patch_ops(
        workflow,
        [
            PatchOp(op="remove_node", node="Extract Vendor Copy", redirect_to="Extract Vendor"),
            PatchOp(op="rewrite_refs", **{"from": "Extract Vendor Copy", "to": "Extract Vendor"}),
            PatchOp(
                op="merge_llm_nodes",
                nodes=["Risk Fraud", "Risk Compliance", "Risk Delay"],
                new_name="Risk Fraud+Risk Compliance+Risk Delay",
            ),
            PatchOp(op="rewrite_refs", **{"from": "Risk Fraud", "to": "Risk Fraud+Risk Compliance+Risk Delay"}),
            PatchOp(op="rewrite_refs", **{"from": "Risk Compliance", "to": "Risk Fraud+Risk Compliance+Risk Delay"}),
            PatchOp(op="rewrite_refs", **{"from": "Risk Delay", "to": "Risk Fraud+Risk Compliance+Risk Delay"}),
        ],
    )
    simulation = simulate_generic(workflow, good, repair[0])
    result = compare_generic(repair[0], simulation)
    assert result.passed, result.reasons
    assert build_patch is not None


def test_import_workflow_endpoint_and_flow(client):
    workflow = invoice_workflow()
    imported = client.post("/api/workflows/import", json=workflow)
    assert imported.status_code == 201
    meta = imported.json()
    assert meta["id"] == "wf_invoice"
    assert meta["node_count"] == 9
    listed = {item["id"] for item in client.get("/api/workflows").json()}
    assert "wf_invoice" in listed

    bad = client.post("/api/workflows/import", json={"name": "broken"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "VALIDATION_ERROR"

    analyzed = client.post("/api/analyze", json={"workflow_id": "wf_invoice"})
    assert analyzed.status_code == 200
    assert analyzed.json()["score"]["score"] >= 0

    started = client.post("/api/repair-runs", json={"workflow_id": "wf_invoice"}).json()
    repaired = _wait(client, f"/api/repair-runs/{started['run_id']}")
    assert repaired["status"] == "PASSED"
