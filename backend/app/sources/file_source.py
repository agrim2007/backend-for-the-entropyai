"""File-source adapter: workflows loaded from data/workflows and created copies."""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.errors import SourceUnavailableError
from app.graph import version_marker
from app.models.core import WorkflowMeta


def utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "workflow"


class FileSource:
    """WorkflowSource backed by JSON files on disk. Works fully offline."""

    mode = "file"

    def __init__(self, workflows_dir: Path, created_dir: Path | None = None) -> None:
        self.workflows_dir = Path(workflows_dir)
        self.created_dir = Path(created_dir) if created_dir else self.workflows_dir / "created"

    def _workflow_files(self) -> list[Path]:
        files = sorted(self.workflows_dir.glob("*.json"))
        uploaded_dir = self.workflows_dir / "uploaded"
        if uploaded_dir.exists():
            files += sorted(uploaded_dir.glob("*.json"))
        if self.created_dir.exists():
            files += sorted(self.created_dir.glob("*.json"))
        return [path for path in files if path.is_file()]

    def _read(self, path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SourceUnavailableError(f"Could not read workflow file {path.name}") from exc

    def _find(self, workflow_id: str) -> Path | None:
        for path in self._workflow_files():
            data = self._read(path)
            if str(data.get("id")) == workflow_id:
                return path
        return None

    def list_workflows(self) -> list[WorkflowMeta]:
        """List workflows found in the workflows directories."""
        metas: list[WorkflowMeta] = []
        for path in self._workflow_files():
            data = self._read(path)
            metas.append(
                WorkflowMeta(
                    id=str(data.get("id", path.stem)),
                    name=str(data.get("name", path.stem)),
                    active=bool(data.get("active", False)),
                    version_marker=version_marker(data),
                    node_count=len(data.get("nodes", [])),
                    updated_at=data.get("updatedAt"),
                )
            )
        return metas

    def get_workflow(self, workflow_id: str) -> dict:
        """Return the original, unredacted workflow JSON from disk."""
        path = self._find(workflow_id)
        if path is None:
            raise SourceUnavailableError(
                f"Workflow '{workflow_id}' not found in {self.workflows_dir}",
                details={"workflow_id": workflow_id},
            )
        return copy.deepcopy(self._read(path))

    def workflow_path(self, workflow_id: str) -> Path | None:
        """Return the file path backing a workflow id (used by tests and tooling)."""
        return self._find(workflow_id)

    def create_workflow(self, body: dict) -> str:
        """Create a new workflow file and return its id. Active is always forced to False."""
        self.created_dir.mkdir(parents=True, exist_ok=True)
        workflow = copy.deepcopy(body)
        new_id = f"wf_{_slug(str(workflow.get('name', 'copy')))}_{uuid4().hex[:6]}"
        workflow["id"] = new_id
        workflow["active"] = False
        workflow["versionId"] = f"v_{uuid4().hex[:8]}"
        workflow["createdAt"] = utc_now()
        workflow["updatedAt"] = utc_now()
        path = self.created_dir / f"{new_id}.json"
        path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")
        return new_id

    def update_workflow(self, workflow_id: str, body: dict) -> None:
        """Overwrite the workflow file with an updated body under the same id."""
        path = self._find(workflow_id)
        if path is None:
            raise SourceUnavailableError(f"Workflow '{workflow_id}' not found")
        workflow = copy.deepcopy(body)
        workflow["id"] = workflow_id
        workflow["versionId"] = f"v_{uuid4().hex[:8]}"
        workflow["updatedAt"] = utc_now()
        path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")

    def delete_workflow(self, workflow_id: str) -> None:
        """Delete a created copy (used for rollback of Mode A writes)."""
        path = self._find(workflow_id)
        if path is None:
            return
        if self.created_dir in path.parents:
            path.unlink()
            return
        raise SourceUnavailableError("Refusing to delete an original workflow file")
