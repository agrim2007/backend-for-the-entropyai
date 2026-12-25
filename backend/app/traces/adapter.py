"""n8n execution adapter: raw execution payload -> our Trace model (outputs redacted)."""

from __future__ import annotations

from typing import Any

from app.graph import is_llm_node, version_marker
from app.models.workflow import NodeRun, Trace
from app.redact import redact_data


def _first_json(node_data: dict) -> dict | None:
    try:
        items = node_data["data"]["main"][0]
    except (KeyError, IndexError, TypeError):
        return None
    if not items:
        return None
    first = items[0]
    if isinstance(first, dict) and isinstance(first.get("json"), dict):
        return first["json"]
    return first if isinstance(first, dict) else None


def convert_execution(raw: dict, workflow: dict | None = None) -> Trace:
    """Convert one n8n execution payload into a redacted Trace with per-node runs."""
    execution_id = str(raw.get("id", ""))
    workflow_id = str(raw.get("workflowId", (workflow or {}).get("id", "")))
    run_data: dict[str, Any] = (
        (raw.get("data") or {}).get("resultData") or {}
    ).get("runData") or {}
    nodes_by_name = {node["name"]: node for node in (workflow or {}).get("nodes", [])}
    combined = "".join(
        str(value) for item in run_data.values() if isinstance(item, list) for value in item
    )
    has_outputs = '"json"' in combined or '"data"' in combined
    workflow_version_id = raw.get("workflowVersionId") or raw.get("versionId")
    current_marker = version_marker(workflow) if workflow else None
    version_matches = True
    if workflow and workflow_version_id is not None and current_marker:
        version_matches = str(workflow_version_id) == str(current_marker)

    node_runs: list[NodeRun] = []
    for node_name, attempts in run_data.items():
        if not isinstance(attempts, list) or not attempts:
            continue
        last = attempts[-1] if isinstance(attempts[-1], dict) else {}
        started_raw = last.get("startTime")
        started_ms = 0
        if isinstance(started_raw, (int, float)):
            started_ms = int(started_raw)
        output = _first_json(last)
        error = last.get("error")
        node_def = nodes_by_name.get(node_name, {"type": last.get("nodeType", "")})
        node_runs.append(
            NodeRun(
                node_name=node_name,
                node_type=str(node_def.get("type", last.get("nodeType", ""))),
                status="error" if error else "success",
                start_ms=started_ms,
                duration_ms=int(last.get("executionTime", 0) or 0),
                retries=max(len(attempts) - 1, 0),
                output=redact_data(output) if output is not None else None,
                error=str(error.get("message")) if isinstance(error, dict) else None,
            )
        )

    started_at = str(raw.get("startedAt", ""))
    started_timestamp: float | None = raw.get("startedAt")
    duration_ms = 0
    if isinstance(started_timestamp, (int, float)) and isinstance(raw.get("stoppedAt"), (int, float)):
        duration_ms = int(raw["stoppedAt"]) - int(started_timestamp)
    trigger_input: dict = {}
    if workflow:
        trigger_names = [
            node["name"]
            for node in workflow.get("nodes", [])
            if "trigger" in str(node.get("type", "")).lower()
        ]
        for node_name in trigger_names:
            attempts = run_data.get(node_name)
            if isinstance(attempts, list) and attempts:
                trigger_input = redact_data(_first_json(attempts[0]) or {})
                break

    llm_runs = [
        run
        for run in node_runs
        if is_llm_node({"type": run.node_type}) or is_llm_node({"name": run.node_name, "type": ""})
    ]
    return Trace(
        execution_id=execution_id,
        workflow_id=workflow_id,
        workflow_version_id=str(workflow_version_id) if workflow_version_id is not None else None,
        started_at=started_at,
        status=str(raw.get("status", "success")),
        duration_ms=duration_ms,
        cost_inr=float(len(llm_runs)) if llm_runs else None,
        node_runs=node_runs,
        trigger_input=trigger_input,
        version_matches=version_matches,
        has_node_outputs=has_outputs,
    )
