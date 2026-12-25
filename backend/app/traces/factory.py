"""Trace source factory and loader with synthetic fallback."""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.errors import SourceUnavailableError, ValidationError
from app.models.workflow import Trace
from app.traces.mcp_trace import McpTraceSource
from app.traces.rest_trace import RestTraceSource
from app.traces.synthetic_trace import SyntheticTraceSource


@dataclass
class TraceLoadResult:
    traces: list[Trace]
    trace_source: str
    fallback_used: bool = False
    note: str = ""


def create_trace_source(settings: Settings, workflow_source=None):
    """Build the configured non-synthetic trace source (rest or mcp)."""
    mode = settings.trace_mode.lower()
    if mode == "rest":
        return RestTraceSource(settings.n8n_base_url, settings.n8n_api_key)
    if mode == "mcp":
        return McpTraceSource(settings.n8n_mcp_url, settings.n8n_mcp_token)
    if mode == "synthetic":
        return SyntheticTraceSource(workflow_source)
    raise ValidationError(f"Unknown TRACE_MODE '{settings.trace_mode}'")


def load_traces(
    settings: Settings,
    workflow_source,
    workflow_id: str,
    workflow: dict,
    limit: int | None = None,
) -> TraceLoadResult:
    """Load traces for a workflow; falls back to synthetic traces when outputs are missing."""
    limit = limit or settings.trace_limit
    mode = settings.trace_mode.lower()
    synthetic = SyntheticTraceSource(workflow_source)
    if mode == "synthetic":
        return TraceLoadResult(traces=synthetic.get_traces(workflow_id, limit), trace_source="synthetic")

    try:
        source = create_trace_source(settings, workflow_source)
        if hasattr(source, "bind"):
            source.bind(workflow)
        metas = source.list_executions(workflow_id, limit)
        traces = [source.get_execution(meta.id) for meta in metas]
    except SourceUnavailableError:
        traces = synthetic.get_traces(workflow_id, limit)
        return TraceLoadResult(
            traces=traces,
            trace_source="synthetic-fallback",
            fallback_used=True,
            note="Execution source unavailable: using synthetic traces.",
        )

    if not traces or not any(trace.has_node_outputs for trace in traces):
        traces = synthetic.get_traces(workflow_id, limit)
        return TraceLoadResult(
            traces=traces,
            trace_source="synthetic-fallback",
            fallback_used=True,
            note=(
                "No node outputs available: using synthetic traces for replay; "
                "duplicate evidence is structural only (medium confidence)."
            ),
        )
    return TraceLoadResult(traces=traces, trace_source=mode)
