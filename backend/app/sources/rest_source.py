"""REST adapter for n8n's public API (fallback when MCP tools are missing)."""

from __future__ import annotations

import copy

import httpx

from app.errors import SourceUnavailableError
from app.graph import version_marker
from app.models.core import WorkflowMeta

_READ_ONLY_FIELDS = {"id", "createdAt", "updatedAt", "versionId", "tags", "shared", "isArchived"}


def _strip_read_only(body: dict) -> dict:
    return {key: copy.deepcopy(value) for key, value in body.items() if key not in _READ_ONLY_FIELDS}


class RestSource:
    """WorkflowSource backed by the n8n REST API (/api/v1/workflows)."""

    mode = "rest"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        if not base_url:
            raise SourceUnavailableError("N8N_BASE_URL is not configured for REST mode")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client = client or httpx.Client(timeout=timeout)

    def _headers(self) -> dict[str, str]:
        return {"X-N8N-API-KEY": self.api_key, "Accept": "application/json"}

    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{self.base_url}/api/v1{path}"
        try:
            response = self._client.request(method, url, headers=self._headers(), **kwargs)
            response.raise_for_status()
            return response.json() if response.content else {}
        except (httpx.HTTPError, ValueError) as exc:
            raise SourceUnavailableError(
                f"n8n REST call failed: {method} {path}",
                details={"error": type(exc).__name__},
            ) from exc

    def list_workflows(self) -> list[WorkflowMeta]:
        """List workflows from n8n (first page, up to 250)."""
        payload = self._request("GET", "/workflows", params={"limit": 250})
        items = payload.get("data", payload if isinstance(payload, list) else [])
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
        """Fetch the full workflow JSON including nodes and connections."""
        return self._request("GET", f"/workflows/{workflow_id}")

    def create_workflow(self, body: dict) -> str:
        """Create a workflow (active forced False) and return its new id."""
        payload = _strip_read_only(body)
        payload["active"] = False
        result = self._request("POST", "/workflows", json=payload)
        return str(result.get("id"))

    def update_workflow(self, workflow_id: str, body: dict) -> None:
        """Update a workflow in place with the writable fields only."""
        allowed = {"name", "nodes", "connections", "settings", "staticData"}
        payload = {key: copy.deepcopy(value) for key, value in body.items() if key in allowed}
        self._request("PUT", f"/workflows/{workflow_id}", json=payload)
