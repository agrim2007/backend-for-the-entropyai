"""Side-effect stubs: DB, email and HTTP calls are recorded, never executed."""

from __future__ import annotations

import json
from urllib.parse import urlparse

from app.graph import is_side_effect_node


def side_effect_for_node(node: dict) -> dict | None:
    """Return the stub side effect for a node, or None when it is not a side-effect node."""
    if not is_side_effect_node(node):
        return None
    node_type = str(node.get("type", "")).lower()
    params = node.get("parameters") or {}
    if any(hint in node_type for hint in ("email", "gmail", "smtp")):
        return {"type": "email", "target": "candidate", "count": 1}
    if any(
        hint in node_type
        for hint in ("postgres", "mysql", "mongo", "supabase", "airtable", "googlesheets")
    ):
        table = str(params.get("table", "records"))
        return {"type": "db_write", "target": table, "count": 1}
    if any(hint in node_type for hint in ("slack", "telegram", "discord")):
        return {"type": "notification", "target": "chat", "count": 1}
    if "httprequest" in node_type or "webhook" in node_type:
        url = str(params.get("url", ""))
        host = urlparse(url).netloc or "external"
        return {"type": "http", "target": host, "count": 1}
    return {"type": "side_effect", "target": node_type or "unknown", "count": 1}


def stub_side_effects(workflow: dict) -> list[dict]:
    """Collect the stub side-effect log for every side-effect node in a workflow."""
    effects: list[dict] = []
    for node in workflow.get("nodes", []):
        effect = side_effect_for_node(node)
        if effect is not None:
            effects.append(effect)
    return effects


def canonical_effects(effects: list[dict]) -> list[str]:
    """Return a sorted canonical representation for comparing side-effect logs."""
    return sorted(json.dumps(effect, sort_keys=True, default=str) for effect in effects)
