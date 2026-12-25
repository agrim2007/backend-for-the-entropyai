"""WorkflowSource adapter interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.models.core import WorkflowMeta


@runtime_checkable
class WorkflowSource(Protocol):
    mode: str

    def list_workflows(self) -> list[WorkflowMeta]:
        """List available workflows."""
        ...

    def get_workflow(self, workflow_id: str) -> dict:
        """Return the original, unredacted workflow JSON."""
        ...

    def create_workflow(self, body: dict) -> str:
        """Create a new workflow and return its new id."""
        ...

    def update_workflow(self, workflow_id: str, body: dict) -> None:
        """Update an existing workflow in place."""
        ...
