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


def test_frontend_served_at_root(client):
    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert "Live backend" in root.text and "EntropyAI" in root.text


def test_connect_supports_get_and_post(client):
    assert client.get("/api/connect").json()["connected"] is True
    assert client.post("/api/connect").json()["connected"] is True


def test_workflow_detail_and_listing(client):
    detail = client.get("/api/workflows/wf_recruitment").json()
    assert detail["scope_status"] == "OK"
    assert len(detail["nodes"]) == 9 and len(detail["edges"]) == 11
    assert detail["score"]["score"] == 48
    assert any(f["type"] == "DUPLICATE_LLM" for f in detail["findings"])
    assert all("category" in node for node in detail["nodes"])
    loop = client.get("/api/workflows/wf_loop").json()
    assert loop["scope_status"] == "OK", "cyclic workflows are scored and patchable"
    assert len(loop["nodes"]) == 5 and len(loop["edges"]) == 5
    assert loop["loop_nodes"], "cycle nodes are flagged"
    assert loop["score"] is not None
    assert loop["warnings"]

    started = client.post("/api/repair-runs", json={"workflow_id": "wf_recruitment"}).json()
    _wait(client, f"/api/repair-runs/{started['run_id']}")
    listed = client.get("/api/repair-runs").json()
    assert any(run["run_id"] == started["run_id"] for run in listed)
    run = next(run for run in listed if run["run_id"] == started["run_id"])
    assert run["attempts"][0]["results"], "attempt results include all fixtures for the UI"
    assert all("reasons" in result for result in run["attempts"][0]["results"])
    assert run["candidate_workflow"]["nodes"], "patched candidate workflow is returned for the UI graph"


def test_apply_then_rollback_removes_inactive_copy(client, settings):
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
    applied = client.post("/api/apply", json={"approval_id": approval["approval_id"]}).json()
    created_file = settings.created_dir / f"{applied['target_workflow_id']}.json"
    assert created_file.exists()

    stored_pr = client.get(f"/api/pull-requests/{pr['pr_id']}").json()
    assert stored_pr["status"] == "APPLIED"
    assert stored_pr["approval_id"] == approval["approval_id"]
    assert stored_pr["apply_result"]["target_workflow_id"] == applied["target_workflow_id"]

    verify = client.post(f"/api/pull-requests/{pr['pr_id']}/verify", json={"actor": "agrim"})
    assert verify.status_code == 200
    verify_body = verify.json()
    assert verify_body["verified"] is True
    assert verify_body["observed_hash"] == applied["after_hash"]
    assert verify_body["target_workflow_id"] == applied["target_workflow_id"]

    rolled = client.post(f"/api/pull-requests/{pr['pr_id']}/rollback", json={"actor": "agrim"})
    assert rolled.status_code == 200
    assert rolled.json()["rolled_back"] is True
    assert not created_file.exists()
    assert client.get(f"/api/pull-requests/{pr['pr_id']}").json()["status"] == "ROLLED_BACK"
    actions = [(a["action"], a["result"]) for a in client.get("/api/audit").json()]
    assert ("rollback", "ROLLED_BACK") in actions

    again = client.post(f"/api/pull-requests/{pr['pr_id']}/rollback", json={})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "VALIDATION_ERROR"
