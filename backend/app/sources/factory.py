"""Select the workflow source adapter from configuration."""

from __future__ import annotations

from app.config import Settings
from app.errors import ValidationError
from app.sources.base import WorkflowSource
from app.sources.file_source import FileSource
from app.sources.mcp_source import McpSource
from app.sources.rest_source import RestSource


def create_workflow_source(settings: Settings) -> WorkflowSource:
    """Build the configured WorkflowSource (file, rest or mcp)."""
    mode = settings.source_mode.lower()
    if mode == "file":
        return FileSource(settings.workflows_dir, settings.created_dir)
    if mode == "rest":
        return RestSource(settings.n8n_base_url, settings.n8n_api_key)
    if mode == "mcp":
        return McpSource(settings.n8n_mcp_url, settings.n8n_mcp_token)
    raise ValidationError(f"Unknown SOURCE_MODE '{settings.source_mode}'")
