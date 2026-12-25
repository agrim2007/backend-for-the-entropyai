"""REST trace adapter for n8n executions."""

from __future__ import annotations

import httpx

from app.errors import SourceUnavailableError
from app.models.workflow import ExecutionMeta, Trace
from app.traces.adapter import convert_execution


class RestTraceSource:
    """TraceSource backed by the n8n REST API (/api/v1/executions)."""

    mode = "rest"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        if not base_url:
            raise SourceUnavailableError("N8N_BASE_URL is not configured for REST trace mode")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client = client or httpx.Client(timeout=timeout)
        self.workflow: dict | None = None

    def bind(self, workflow: dict) -> None:
        """Bind the current workflow so executions can be mapped to node types."""
        self.workflow = workflow

    def _request(self, path: str, **kwargs) -> dict:
        url = f"{self.base_url}/api/v1{path}"
        try:
            response = self._client.get(
                url, headers={"X-N8N-API-KEY": self.api_key}, **kwargs
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SourceUnavailableError(
                f"n8n REST executions call failed: {path}",
                details={"error": type(exc).__name__},
            ) from exc

    def list_executions(self, workflow_id: str, limit: int = 50) -> list[ExecutionMeta]:
        """List recent executions for one workflow."""
        payload = self._request("/executions", params={"workflowId": workflow_id, "limit": limit})
        items = payload.get("data", payload if isinstance(payload, list) else [])
        return [
            ExecutionMeta(
                id=str(item.get("id")),
                workflow_id=workflow_id,
                status=str(item.get("status", "")),
                started_at=str(item.get("startedAt", "")),
                duration_ms=0,
            )
            for item in items[:limit]
        ]

    def get_execution(self, execution_id: str) -> Trace:
        """Fetch one execution with data and convert it to a Trace."""
        raw = self._request(f"/executions/{execution_id}", params={"includeData": "true"})
        return convert_execution(raw, self.workflow)
