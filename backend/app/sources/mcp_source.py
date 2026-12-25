"""MCP client adapter for n8n workflow tools (streamable HTTP).

Tool names depend on the MCP server in use; override them through the environment if yours differ:
N8N_MCP_TOOL_LIST, N8N_MCP_TOOL_GET, N8N_MCP_TOOL_CREATE, N8N_MCP_TOOL_UPDATE.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from app.errors import SourceUnavailableError
from app.graph import version_marker
from app.models.core import WorkflowMeta


def _parse_tool_result(result: Any) -> Any:
    """Extract JSON payloads from an MCP call_tool result."""
    content = getattr(result, "content", None) or []
    texts: list[str] = []
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            texts.append(text)
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return texts[0]
    parsed: list[Any] = []
    for text in texts:
        try:
            parsed.append(json.loads(text))
        except json.JSONDecodeError:
            parsed.append(text)
    return parsed


async def _call_tool_async(
    url: str, token: str, tool_name: str, arguments: dict, timeout: int = 30
) -> Any:
    try:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
    except ImportError as exc:  # pragma: no cover - dependency is optional at import time
        raise SourceUnavailableError("The 'mcp' package is required for MCP mode") from exc

    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with streamablehttp_client(url, headers=headers, timeout=timeout) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)
            is_error = getattr(result, "isError", False)
            payload = _parse_tool_result(result)
            if is_error:
                raise SourceUnavailableError(
                    f"MCP tool '{tool_name}' returned an error",
                    details={"tool": tool_name},
                )
            return payload


def call_mcp_tool(url: str, token: str, tool_name: str, arguments: dict) -> Any:
    """Synchronously invoke one MCP tool over streamable HTTP."""
    if not url:
        raise SourceUnavailableError("N8N_MCP_URL is not configured for MCP mode")
    try:
        return asyncio.run(_call_tool_async(url, token, tool_name, arguments))
    except SourceUnavailableError:
        raise
    except Exception as exc:  # pragma: no cover - transport errors vary by MCP version
        raise SourceUnavailableError(
            f"MCP tool '{tool_name}' call failed",
            details={"error": type(exc).__name__},
        ) from exc


def tool_name(env_name: str, default: str) -> str:
    """Read a configurable MCP tool name from the environment."""
    return os.getenv(env_name, default).strip() or default


class McpSource:
    """WorkflowSource backed by an n8n MCP server. Tool names are mapped here only."""

    mode = "mcp"

    def __init__(self, url: str, token: str = "") -> None:
        if not url:
            raise SourceUnavailableError("N8N_MCP_URL is not configured for MCP mode")
        self.url = url
        self.token = token

    def _call(self, tool: str, arguments: dict) -> Any:
        return call_mcp_tool(self.url, self.token, tool, arguments)

    def list_workflows(self) -> list[WorkflowMeta]:
        """List workflows through the MCP server's list tool."""
        payload = self._call(tool_name("N8N_MCP_TOOL_LIST", "list_workflows"), {})
        items = payload if isinstance(payload, list) else payload.get("data", payload.get("workflows", []))
        return [
            WorkflowMeta(
                id=str(item.get("id")),
                name=str(item.get("name", "")),
                active=bool(item.get("active", False)),
                version_marker=version_marker(item),
                node_count=len(item.get("nodes", []) or []),
                updated_at=item.get("updatedAt"),
            )
            for item in items
        ]

    def get_workflow(self, workflow_id: str) -> dict:
        """Fetch the full workflow JSON through the MCP get tool."""
        payload = self._call(
            tool_name("N8N_MCP_TOOL_GET", "get_workflow"), {"workflow_id": workflow_id}
        )
        if not isinstance(payload, dict) or "nodes" not in payload:
            raise SourceUnavailableError(
                "MCP get_workflow did not return a workflow with nodes/connections",
                details={"workflow_id": workflow_id},
            )
        return payload

    def create_workflow(self, body: dict) -> str:
        """Create a workflow through the MCP create tool and return its id."""
        payload = self._call(tool_name("N8N_MCP_TOOL_CREATE", "create_workflow"), {"workflow": body})
        if isinstance(payload, dict):
            return str(payload.get("id", ""))
        return str(payload)

    def update_workflow(self, workflow_id: str, body: dict) -> None:
        """Update a workflow through the MCP update tool."""
        self._call(
            tool_name("N8N_MCP_TOOL_UPDATE", "update_workflow"),
            {"workflow_id": workflow_id, "workflow": body},
        )
