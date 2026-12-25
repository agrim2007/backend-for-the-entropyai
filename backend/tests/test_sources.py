import json
from pathlib import Path

import httpx
import pytest
from app.errors import SourceUnavailableError
from app.sources.file_source import FileSource
from app.sources.rest_source import RestSource
from app.traces.adapter import convert_execution
from app.traces.rest_trace import RestTraceSource

REPO_ROOT = Path(__file__).resolve().parents[2]

WORKFLOW = {
    "id": "w1",
    "name": "Test Workflow",
    "active": False,
    "versionId": "v1",
    "nodes": [
        {"id": "1", "name": "Start", "type": "n8n-nodes-base.manualTrigger", "parameters": {}},
        {
            "id": "2",
            "name": "Ask LLM",
            "type": "@n8n/n8n-nodes-langchain.chainLlm",
            "parameters": {"text": "Summarize {{ $node[\"Start\"].json }}"},
        },
    ],
    "connections": {"Start": {"main": [[{"node": "Ask LLM", "type": "main", "index": 0}]]}},
}


def _handler(request: httpx.Request) -> httpx.Response:
    assert request.headers.get("X-N8N-API-KEY") == "secret-key"
    if request.method == "GET" and request.url.path == "/api/v1/workflows":
        return httpx.Response(
            200,
            json={"data": [{"id": "w1", "name": "Test Workflow", "active": False, "versionId": "v1"}]},
        )
    if request.method == "GET" and request.url.path == "/api/v1/workflows/w1":
        return httpx.Response(200, json=WORKFLOW)
    if request.method == "POST" and request.url.path == "/api/v1/workflows":
        body = json.loads(request.content)
        assert body["active"] is False
        assert "id" not in body and "versionId" not in body
        return httpx.Response(200, json={"id": "w2"})
    if request.method == "PUT" and request.url.path == "/api/v1/workflows/w1":
        body = json.loads(request.content)
        assert set(body) <= {"name", "nodes", "connections", "settings", "staticData"}
        return httpx.Response(200, json={"id": "w1"})
    if request.method == "GET" and request.url.path == "/api/v1/executions":
        return httpx.Response(200, json={"data": [{"id": 11, "status": "success", "startedAt": "x"}]})
    if request.method == "GET" and request.url.path == "/api/v1/executions/11":
        return httpx.Response(
            200,
            json={
                "id": 11,
                "workflowId": "w1",
                "workflowVersionId": "v1",
                "status": "success",
                "startedAt": 1000,
                "stoppedAt": 4500,
                "data": {
                    "resultData": {
                        "runData": {
                            "Start": [{"startTime": 0, "executionTime": 10, "data": {"main": [[{"json": {"email": "user@example.com"}}]]}}],
                            "Ask LLM": [
                                {"startTime": 10, "executionTime": 3000, "data": {"main": [[{"json": {"summary": "ok", "email": "x@example.com"}}]]}}
                            ],
                        }
                    }
                },
            },
        )
    return httpx.Response(404)


def test_rest_source_workflow_crud():
    client = httpx.Client(transport=httpx.MockTransport(_handler))
    source = RestSource("https://n8n.example", "secret-key", client=client)
    metas = source.list_workflows()
    assert metas[0].id == "w1" and metas[0].version_marker == "v1"
    workflow = source.get_workflow("w1")
    assert workflow["name"] == "Test Workflow"
    new_id = source.create_workflow(workflow)
    assert new_id == "w2"
    source.update_workflow("w1", workflow)


def test_rest_missing_base_url_raises():
    with pytest.raises(SourceUnavailableError):
        RestSource("", "key")


def test_rest_trace_source_and_adapter():
    client = httpx.Client(transport=httpx.MockTransport(_handler))
    source = FileSource(REPO_ROOT / "data" / "workflows")
    workflow = {
        "id": "w1",
        "versionId": "v1",
        "nodes": [
            {"name": "Start", "type": "n8n-nodes-base.manualTrigger"},
            {"name": "Ask LLM", "type": "@n8n/n8n-nodes-langchain.chainLlm"},
        ],
    }
    tracer = RestTraceSource("https://n8n.example", "secret-key", client=client)
    tracer.bind(workflow)
    metas = tracer.list_executions("w1", 10)
    assert metas[0].id == "11"
    trace = tracer.get_execution("11")
    assert trace.version_matches is True
    assert trace.duration_ms == 3500
    assert len(trace.node_runs) == 2
    assert trace.trigger_input["email"] == "***REDACTED***"
    assert trace.node_runs[1].output["email"] == "***REDACTED***"
    assert trace.cost_inr == 1.0
    assert source.list_workflows()


def test_adapter_version_mismatch_is_ignored():
    raw = {"id": 5, "workflowId": "w1", "workflowVersionId": "old", "status": "success"}
    trace = convert_execution(raw, WORKFLOW)
    assert trace.version_matches is False
    assert trace.has_node_outputs is False
