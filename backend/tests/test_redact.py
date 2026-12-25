from app.patches.ops import apply_patch_ops
from app.redact import REDACTED, Redactor, contains_redaction_marker, redact_data, redact_text


def test_redacts_sensitive_keys_and_values():
    payload = {
        "apiKey": "plain-secret-value",
        "headers": {"Authorization": "Bearer abc.def.ghi"},
        "note": "contact jane.doe@example.com or call +91 98765 43210",
        "nested": [{"password": "hunter2"}, {"safe": "visible"}],
        "key_like": "sk-abcdefghijklmnopqrstuvwxyz123456",
    }
    redacted = redact_data(payload)
    assert redacted["apiKey"] == REDACTED
    assert redacted["headers"]["Authorization"] == REDACTED
    assert redacted["nested"][0]["password"] == REDACTED
    assert redacted["nested"][1]["safe"] == "visible"
    assert REDACTED in redacted["note"]
    assert "jane.doe" not in str(redacted)
    assert "98765" not in str(redacted)
    assert REDACTED in redacted["key_like"]
    assert contains_redaction_marker(redacted)
    assert not contains_redaction_marker(payload)


def test_does_not_redact_version_or_date_strings():
    text = "versionId v1-2026-01-10 updatedAt 2026-01-10T09:00:00Z"
    assert redact_text(text) == text


def test_redactor_class_wrapper():
    redactor = Redactor()
    assert redactor.redact({"token": "abc"}) == {"token": REDACTED}
    assert redactor.contains_marker(redactor.redact({"token": "abc"}))


def test_redacted_json_never_reaches_write_path():
    """The patch applies ops to the original JSON; the redacted copy must never be written."""
    original = {
        "id": "wf_secret",
        "name": "Secret Workflow",
        "versionId": "v1",
        "nodes": [
            {
                "id": "1",
                "name": "Call API",
                "type": "n8n-nodes-base.httpRequest",
                "parameters": {
                    "method": "POST",
                    "url": "https://api.example.com/v1?apiKey=real-secret-key-1234567890",
                    "headers": {"Authorization": "Bearer real-token-xyz"},
                },
            },
            {
                "id": "2",
                "name": "Save",
                "type": "n8n-nodes-base.postgres",
                "parameters": {"operation": "insert", "table": "t"},
            },
            {
                "id": "3",
                "name": "Dup",
                "type": "n8n-nodes-base.httpRequest",
                "parameters": {"method": "POST", "url": "https://api.example.com/v1?apiKey=real-secret-key-1234567890"},
            },
        ],
        "connections": {"Call API": {"main": [[{"node": "Save", "type": "main", "index": 0}]]}},
    }
    redacted = redact_data(original)
    assert contains_redaction_marker(redacted)
    assert "real-secret-key" not in str(redacted)
    assert "real-token-xyz" not in str(redacted)

    from app.models.patch import PatchOp

    ops = [PatchOp(op="remove_node", node="Dup")]
    patched = apply_patch_ops(original, ops)
    assert not contains_redaction_marker(patched)
    assert "real-secret-key-1234567890" in patched["nodes"][0]["parameters"]["url"]
    assert "real-token-xyz" in patched["nodes"][0]["parameters"]["headers"]["Authorization"]
