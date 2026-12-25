from app.analyzer.detectors import detect_findings
from app.models.core import FindingType, TraceMetrics
from app.patches.generator import build_patch
from app.patches.ops import apply_patch_ops, validate_patched_workflow


def _rich_workflow() -> dict:
    http_params = {
        "url": "https://api.openai.com/v1/chat/completions",
        "sendHeaders": True,
        "headerParameters": {
            "parameters": [{"name": "Authorization", "value": "Bearer sk-PASTE-YOUR-KEY-HERE"}]
        },
    }
    set_fields = {
        "mode": "manual",
        "assignments": {
            "assignments": [
                {"name": "message", "value": "={{ $json.body.message }}", "type": "string"},
                {"name": "sessionId", "value": "={{ $json.body.sessionId }}", "type": "string"},
            ]
        },
    }
    set_fields_bracket = {
        "mode": "manual",
        "assignments": {
            "assignments": [
                {"name": "message", "value": "={{ $json['body']['message'] }}", "type": "string"},
                {"name": "sessionId", "value": "={{ $json[\"body\"][\"sessionId\"] }}", "type": "string"},
            ]
        },
    }
    return {
        "name": "Rich messy workflow",
        "nodes": [
            {"name": "Start", "type": "n8n-nodes-base.webhook", "parameters": {"httpMethod": "POST"}},
            {"name": "Set", "type": "n8n-nodes-base.set", "parameters": set_fields},
            {"name": "Set copy", "type": "n8n-nodes-base.set", "parameters": set_fields_bracket},
            {"name": "HTTP Request", "type": "n8n-nodes-base.httpRequest", "parameters": http_params},
            {"name": "HTTP Request1", "type": "n8n-nodes-base.httpRequest", "parameters": http_params},
            {"name": "Respond", "type": "n8n-nodes-base.respondToWebhook", "parameters": {}},
            {"name": "Agent", "type": "@n8n/n8n-nodes-langchain.agent", "parameters": {}},
            {
                "name": "Model A",
                "type": "@n8n/n8n-nodes-langchain.lmChatOpenAi",
                "parameters": {"model": {"value": "gpt-4o-mini"}},
            },
            {
                "name": "Model B",
                "type": "@n8n/n8n-nodes-langchain.lmChatOpenAi",
                "parameters": {"model": {"value": "gpt-3.5-turbo"}},
            },
            {
                "name": "Memory",
                "type": "@n8n/n8n-nodes-langchain.memoryBufferWindow",
                "parameters": {"sessionKey": "={{ $json.sesionId }}"},
            },
            {"name": "Slack", "type": "n8n-nodes-base.slack", "parameters": {"text": "={{ $json.output }}"}},
        ],
        "connections": {
            "Start": {"main": [[{"node": "Set", "type": "main", "index": 0}]]},
            "Set": {"main": [[{"node": "Set copy", "type": "main", "index": 0}]]},
            "Set copy": {"main": [[{"node": "Agent", "type": "main", "index": 0}]]},
            "Agent": {
                "main": [
                    [
                        {"node": "Respond", "type": "main", "index": 0},
                        {"node": "HTTP Request", "type": "main", "index": 0},
                    ]
                ]
            },
            "HTTP Request": {"main": [[{"node": "HTTP Request1", "type": "main", "index": 0}]]},
            "HTTP Request1": {"main": [[{"node": "Respond", "type": "main", "index": 0}]]},
            "Model A": {
                "ai_languageModel": [[{"node": "Agent", "type": "ai_languageModel", "index": 0}]]
            },
            "Model B": {
                "ai_languageModel": [[{"node": "Agent", "type": "ai_languageModel", "index": 0}]]
            },
            "Memory": {"ai_memory": [[{"node": "Agent", "type": "ai_memory", "index": 0}]]},
        },
    }


def test_rich_workflow_detects_and_fixes_structural_issues(settings):
    workflow = _rich_workflow()
    findings = detect_findings(workflow, [], TraceMetrics(), settings)
    types = {finding.type for finding in findings}
    assert {
        FindingType.DUPLICATE_LLM,
        FindingType.DUPLICATE_HTTP,
        FindingType.REDUNDANT_SET,
        FindingType.BROKEN_EXPRESSION,
        FindingType.HARDCODED_SECRET,
        FindingType.DEAD_NODE,
    } <= types

    patch = build_patch(workflow, findings, strategy="dedupe", description="rich fixes")
    op_kinds = [op.op for op in patch.ops]
    assert "remove_node" in op_kinds
    assert "set_param" in op_kinds
    assert "replace_in_params" in op_kinds

    patched = apply_patch_ops(workflow, patch.ops)
    validate_patched_workflow(patched)
    names = {node["name"] for node in patched["nodes"]}
    assert "Model B" not in names
    assert "Model A" in names
    assert "HTTP Request1" not in names
    assert "HTTP Request" in names
    assert "Set copy" not in names
    assert "Set" in names
    assert "Slack" not in names
    memory = next(node for node in patched["nodes"] if node["name"] == "Memory")
    assert memory["parameters"]["sessionKey"] == "={{ $json.sessionId }}"
    http_node = next(node for node in patched["nodes"] if node["name"] == "HTTP Request")
    header = http_node["parameters"]["headerParameters"]["parameters"][0]["value"]
    assert header == "=Bearer {{ $env.OPENAI_API_KEY }}"
    targets = [
        edge["node"]
        for branch in patched["connections"]["HTTP Request"]["main"]
        for edge in branch
    ]
    assert "Respond" in targets
