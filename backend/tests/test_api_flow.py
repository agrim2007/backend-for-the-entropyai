import json
import time


def _wait(client, path: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    payload: dict = {}
    while time.time() < deadline:
        payload = client.get(path).json()
        if payload.get("status") != "REPLAYING":
            return payload
        time.sleep(0.1)
    return payload


def test_full_demo_flow(client, settings):
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"

    connect = client.post("/api/connect").json()
    assert connect["connected"] is True
    assert connect["source_mode"] == "file"
    assert connect["trace_mode"] == "synthetic"
    assert connect["replay_mode"] == "mock"

    workflows = {w["id"] for w in client.get("/api/workflows").json()}
    assert {"wf_recruitment", "wf_loop", "wf_dead_node"}.issubset(workflows)

    analyze = client.post("/api/analyze", json={"workflow_id": "wf_recruitment"})
    assert analyze.status_code == 200
    analysis = analyze.json()
    assert analysis["score"]["score"] == 48
    assert analysis["score"]["band"] == "yellow"
    assert len(analysis["nodes"]) == 9
    assert analysis["runs_used"] == 45 and analysis["runs_ignored"] == 5
    finding_types = [finding["type"] for finding in analysis["findings"]]
    assert "DUPLICATE_LLM" in finding_types and "MERGE_CANDIDATE" in finding_types
    duplicate = next(f for f in analysis["findings"] if f["type"] == "DUPLICATE_LLM")
    assert duplicate["evidence"]["identical_runs"] == 45
    analysis_id = analysis["analysis_id"]
    stored = client.get(f"/api/analysis/{analysis_id}").json()
    assert stored["score"]["score"] == 48

    sandbox = client.post(
        "/api/sandbox/estimate",
        json={"analysis_id": analysis_id, "action": "remove_node", "target_nodes": ["Summary B"]},
    ).json()
    assert sandbox["llm_calls_before"] == 5 and sandbox["llm_calls_after"] == 4
    assert sandbox["score_before"] == 48
    assert sandbox["cost_per_month_before"] == 5000 and sandbox["cost_per_month_after"] == 4000
    assert sandbox["label"] == "Estimated, not tested"
    assert any("Summary B" in warning for warning in sandbox["warnings"])

    started = client.post("/api/repair-runs", json={"workflow_id": "wf_recruitment"})
    assert started.status_code == 201
    run_id = started.json()["run_id"]
    assert started.json()["status"] == "REPLAYING"
    repair = _wait(client, f"/api/repair-runs/{run_id}")
    assert repair["final"] == "PASSED"
    assert len(repair["attempts"]) == 2
    assert repair["attempts"][0]["repair_passed"] == 17
    assert repair["attempts"][0]["repair_total"] == 20
    assert repair["attempts"][1]["repair_passed"] == 20
    assert repair["attempts"][1]["heldout_passed"] == 10
    assert repair["heldout_summary"]["total"] == 10
    assert repair["fairness"]["passed"] == 4 and repair["fairness"]["total"] == 4
    assert repair["score_before"]["score"] == 48
    assert repair["score_after"]["score"] == 17
    assert repair["report"]["before"]["llm_calls"] == 5
    assert repair["report"]["after"]["llm_calls"] == 3
    assert repair["report"]["before"]["monthly_cost"] == 5000
    assert repair["report"]["after"]["monthly_cost"] == 3000

    pr = client.post(
        "/api/pull-requests", json={"workflow_id": "wf_recruitment", "repair_run_id": run_id}
    )
    assert pr.status_code == 201
    pr_id = pr.json()["pr_id"]
    assert pr.json()["status"] == "PASSED"
    assert pr.json()["validator_caught"] is None

    blocked = client.post(
        f"/api/pull-requests/{pr_id}/approve", json={"approved_by": "agrim", "write_mode": "A"}
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "APPROVAL_REQUIRED"

    validator = client.post("/api/validator-runs", json={}).json()
    assert validator["total"] == 10
    assert validator["caught"] == sum(1 for case in validator["details"] if case["caught"])
    assert len(validator["details"]) == 10

    pr2 = client.post(
        "/api/pull-requests", json={"workflow_id": "wf_recruitment", "repair_run_id": run_id}
    ).json()
    assert pr2["validator_caught"] == validator["caught"]
    assert pr2["validator_total"] == 10
    pr_id = pr2["pr_id"]

    no_approval = client.post("/api/apply", json={"approval_id": "ap_missing"})
    assert no_approval.status_code == 403
    assert no_approval.json()["error"]["code"] == "APPROVAL_REQUIRED"

    approval = client.post(
        f"/api/pull-requests/{pr_id}/approve", json={"approved_by": "agrim", "write_mode": "A"}
    ).json()
    assert approval["decision"] == "approved"

    applied = client.post("/api/apply", json={"approval_id": approval["approval_id"], "mode": "A"})
    assert applied.status_code == 200
    result = applied.json()
    assert result["verified"] is True
    assert result["active"] is False
    assert result["target_name"] == "[EntropyAI v2] Recruitment Screening"
    created = json.loads(
        (settings.created_dir / f"{result['target_workflow_id']}.json").read_text(encoding="utf-8")
    )
    assert created["active"] is False
    assert "Summary B" not in [n["name"] for n in created["nodes"]]
    original = json.loads(
        (settings.workflows_dir / "recruitment.json").read_text(encoding="utf-8")
    )
    assert original["name"] == "Recruitment Screening"
    assert len(original["nodes"]) == 9

    report = client.get(f"/api/report/{pr_id}")
    assert report.status_code == 200
    report_payload = report.json()["report"]
    assert (
        report_payload["replay"]["sentence"]
        == "Tested on 30 fixtures (20 repair, 10 held-out): no failures observed."
    )
    assert "10%" in report_payload["replay"]["confidence_note"]
    assert any("sampled, not proven" in line for line in report_payload["honesty"])
    assert "Approval Report" in report.json()["html"]

    audit = client.get("/api/audit").json()
    actions = [(entry["action"], entry["result"]) for entry in audit]
    assert ("approve", "APPROVED") in actions
    assert ("apply", "APPLIED") in actions


def test_stale_workflow_and_reject_and_out_of_scope(client, settings):
    loop_response = client.post("/api/analyze", json={"workflow_id": "wf_loop"})
    assert loop_response.status_code == 200
    loop_analysis = loop_response.json()
    assert loop_analysis["loop_nodes"], "cycles are flagged, not blocking"
    assert loop_analysis["score"] is not None
    assert loop_analysis["warnings"]

    dead = client.post("/api/analyze", json={"workflow_id": "wf_dead_node"}).json()
    dead_findings = [f for f in dead["findings"] if f["type"] == "DEAD_NODE"]
    assert dead_findings and dead_findings[0]["nodes"] == ["Manual Review Notification"]
    propose = client.post(
        "/api/patches/propose", json={"analysis_id": dead["analysis_id"], "strategy": "consolidate"}
    ).json()
    assert all(
        "Manual Review Notification" not in json.dumps(op) for op in propose["patch"]["ops"]
    )

    started = client.post("/api/repair-runs", json={"workflow_id": "wf_recruitment"}).json()
    _wait(client, f"/api/repair-runs/{started['run_id']}")
    client.post("/api/validator-runs", json={})
    pr = client.post(
        "/api/pull-requests",
        json={"workflow_id": "wf_recruitment", "repair_run_id": started["run_id"]},
    ).json()
    approval = client.post(
        f"/api/pull-requests/{pr['pr_id']}/approve",
        json={"approved_by": "agrim", "write_mode": "A"},
    ).json()

    path = settings.workflows_dir / "recruitment.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["versionId"] = "v2-edited"
    path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")

    stale = client.post("/api/apply", json={"approval_id": approval["approval_id"], "mode": "A"})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_WORKFLOW"
    assert client.get(f"/api/pull-requests/{pr['pr_id']}").json()["status"] == "ABORTED_STALE"

    pr_for_reject = client.post(
        "/api/pull-requests",
        json={"workflow_id": "wf_recruitment", "repair_run_id": started["run_id"]},
    ).json()
    rejected = client.post(
        f"/api/pull-requests/{pr_for_reject['pr_id']}/reject", json={"reason": "not now"}
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "REJECTED"
