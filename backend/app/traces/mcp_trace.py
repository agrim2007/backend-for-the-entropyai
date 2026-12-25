"""MCP trace adapter for n8n executions."""

from __future__ import annotations

from app.models.workflow import ExecutionMeta, Trace
from app.sources.mcp_source import call_mcp_tool, tool_name
from app.traces.adapter import convert_execution


class McpTraceSource:
    """TraceSource backed by an n8n MCP server's execution tools."""

    mode = "mcp"

    def __init__(self, url: str, token: str = "") -> None:
        self.url = url
        self.token = token
        self.workflow: dict | None = None

    def bind(self, workflow: dict) -> None:
        """Bind the current workflow so executions can be mapped to node types."""
        self.workflow = workflow

    def list_executions(self, workflow_id: str, limit: int = 50) -> list[ExecutionMeta]:
        """List recent executions through the MCP server."""
        payload = call_mcp_tool(
            self.url,
            self.token,
            tool_name("N8N_MCP_TOOL_LIST_EXECUTIONS", "list_executions"),
            {"workflow_id": workflow_id, "limit": limit},
        )
        items = payload if isinstance(payload, list) else payload.get("data", payload.get("executions", []))
        return [
            ExecutionMeta(
                id=str(item.get("id")),
                workflow_id=workflow_id,
                status=str(item.get("status", "")),
                started_at=str(item.get("startedAt", "")),
                duration_ms=int(item.get("duration_ms", 0) or 0),
            )
            for item in items[:limit]
        ]

    def get_execution(self, execution_id: str) -> Trace:
        """Fetch one execution (with data) through the MCP server."""
        payload = call_mcp_tool(
            self.url,
            self.token,
            tool_name("N8N_MCP_TOOL_GET_EXECUTION", "get_execution"),
            {"execution_id": execution_id, "include_data": True},
        )
        return convert_execution(payload if isinstance(payload, dict) else {}, self.workflow)
