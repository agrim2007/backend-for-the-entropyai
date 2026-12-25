"""Persistence helper around SQLModel tables for redacted run data."""

from __future__ import annotations

import json
from uuid import uuid4

from sqlmodel import Session, SQLModel, create_engine, select

from app.db import (
    AnalysisRow,
    ApprovalRow,
    AuditRow,
    BackupRow,
    PatchRow,
    PullRequestRow,
    RepairRunRow,
    ReplayRunRow,
    SnapshotRow,
    ValidatorRunRow,
    WriteResultRow,
)
from app.models.core import AuditEntry
from app.sources.file_source import utc_now


def _dumps(payload: dict) -> str:
    return json.dumps(payload, default=str)


class Store:
    """Database access for analyses, patches, runs, approvals, backups and audit entries."""

    def __init__(self, database_url: str) -> None:
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(database_url, connect_args=connect_args)
        SQLModel.metadata.create_all(self.engine)

    # -- generic JSON row helpers ------------------------------------------------
    def _save(self, row) -> None:
        with Session(self.engine) as session:
            session.merge(row)
            session.commit()

    def _get_one(self, model, key: str):
        with Session(self.engine) as session:
            return session.get(model, key)

    # -- analyses -----------------------------------------------------------------
    def save_analysis(self, payload: dict) -> str:
        analysis_id = payload.get("analysis_id") or f"an_{uuid4().hex[:10]}"
        payload = {**payload, "analysis_id": analysis_id}
        now = payload.get("created_at") or utc_now()
        self._save(
            AnalysisRow(
                id=analysis_id,
                workflow_id=payload.get("workflow_id", ""),
                payload=_dumps(payload),
                created_at=now,
            )
        )
        return analysis_id

    def get_analysis(self, analysis_id: str) -> dict | None:
        row = self._get_one(AnalysisRow, analysis_id)
        return json.loads(row.payload) if row else None

    def latest_analysis_for_workflow(self, workflow_id: str) -> dict | None:
        with Session(self.engine) as session:
            rows = session.exec(
                select(AnalysisRow).where(AnalysisRow.workflow_id == workflow_id)
            ).all()
        if not rows:
            return None
        rows.sort(key=lambda row: row.created_at)
        return json.loads(rows[-1].payload)

    # -- patches ------------------------------------------------------------------
    def save_patch(self, workflow_id: str, analysis_id: str, payload: dict, status: str = "PROPOSED") -> str:
        patch_id = payload["patch_id"]
        self._save(
            PatchRow(
                id=patch_id,
                workflow_id=workflow_id,
                analysis_id=analysis_id,
                status=status,
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return patch_id

    def get_patch(self, patch_id: str) -> dict | None:
        row = self._get_one(PatchRow, patch_id)
        if row is None:
            return None
        payload = json.loads(row.payload)
        payload["_workflow_id"] = row.workflow_id
        payload["_analysis_id"] = row.analysis_id
        payload["_status"] = row.status
        return payload

    def set_patch_status(self, patch_id: str, status: str) -> None:
        row = self._get_one(PatchRow, patch_id)
        if row is not None:
            row.status = status
            self._save(row)

    # -- replay runs --------------------------------------------------------------
    def save_replay_run(self, payload: dict) -> str:
        run_id = payload.get("run_id") or f"rr_{uuid4().hex[:10]}"
        payload["run_id"] = run_id
        self._save(
            ReplayRunRow(
                id=run_id,
                patch_id=payload.get("patch_id", ""),
                status=payload.get("status", "REPLAYING"),
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return run_id

    def get_replay_run(self, run_id: str) -> dict | None:
        row = self._get_one(ReplayRunRow, run_id)
        return json.loads(row.payload) if row else None

    # -- repair runs --------------------------------------------------------------
    def save_repair_run(self, payload: dict) -> str:
        run_id = payload.get("run_id") or f"rep_{uuid4().hex[:10]}"
        payload["run_id"] = run_id
        self._save(
            RepairRunRow(
                id=run_id,
                workflow_id=payload.get("workflow_id", ""),
                status=payload.get("status", "REPLAYING"),
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return run_id

    def get_repair_run(self, run_id: str) -> dict | None:
        row = self._get_one(RepairRunRow, run_id)
        return json.loads(row.payload) if row else None

    def list_repair_runs(self) -> list[dict]:
        """Return all repair runs ordered oldest first."""
        with Session(self.engine) as session:
            rows = session.exec(select(RepairRunRow)).all()
        rows.sort(key=lambda row: row.created_at)
        return [json.loads(row.payload) for row in rows]

    # -- validator runs -----------------------------------------------------------
    def save_validator_run(self, payload: dict) -> str:
        run_id = payload.get("run_id") or f"val_{uuid4().hex[:10]}"
        payload["run_id"] = run_id
        self._save(
            ValidatorRunRow(
                id=run_id,
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return run_id

    def get_validator_run(self, run_id: str) -> dict | None:
        row = self._get_one(ValidatorRunRow, run_id)
        return json.loads(row.payload) if row else None

    def latest_validator_run(self) -> dict | None:
        with Session(self.engine) as session:
            rows = session.exec(select(ValidatorRunRow)).all()
        if not rows:
            return None
        rows.sort(key=lambda row: row.created_at)
        return json.loads(rows[-1].payload)

    # -- pull requests ------------------------------------------------------------
    def save_pull_request(self, payload: dict) -> str:
        pr_id = payload.get("pr_id") or f"pr_{uuid4().hex[:10]}"
        payload["pr_id"] = pr_id
        self._save(
            PullRequestRow(
                id=pr_id,
                workflow_id=payload.get("workflow_id", ""),
                patch_id=payload.get("patch", {}).get("patch_id", ""),
                status=payload.get("status", "PASSED"),
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return pr_id

    def get_pull_request(self, pr_id: str) -> dict | None:
        row = self._get_one(PullRequestRow, pr_id)
        return json.loads(row.payload) if row else None

    def list_pull_requests(self) -> list[dict]:
        with Session(self.engine) as session:
            rows = session.exec(select(PullRequestRow)).all()
        rows.sort(key=lambda row: row.created_at)
        return [json.loads(row.payload) for row in rows]

    def update_pull_request_payload(self, pr_id: str, updates: dict) -> None:
        """Merge top-level fields into a stored pull request payload."""
        row = self._get_one(PullRequestRow, pr_id)
        if row is None:
            return
        payload = json.loads(row.payload)
        payload.update(updates)
        row.payload = _dumps(payload)
        if "status" in updates:
            row.status = str(updates["status"])
        self._save(row)

    def set_pull_request_status(self, pr_id: str, status: str) -> None:
        row = self._get_one(PullRequestRow, pr_id)
        if row is None:
            return
        payload = json.loads(row.payload)
        payload["status"] = status
        row.payload = _dumps(payload)
        row.status = status
        self._save(row)

    # -- approvals ----------------------------------------------------------------
    def save_approval(self, payload: dict) -> str:
        approval_id = payload.get("approval_id") or f"ap_{uuid4().hex[:10]}"
        payload["approval_id"] = approval_id
        self._save(
            ApprovalRow(
                id=approval_id,
                pr_id=payload.get("pr_id", ""),
                patch_id=payload.get("patch_id", ""),
                payload=_dumps(payload),
                created_at=payload.get("created_at") or utc_now(),
            )
        )
        return approval_id

    def get_approval(self, approval_id: str) -> dict | None:
        row = self._get_one(ApprovalRow, approval_id)
        return json.loads(row.payload) if row else None

    # -- audit (append-only) ------------------------------------------------------
    def add_audit(
        self,
        actor: str,
        action: str,
        workflow_id: str,
        patch_id: str | None = None,
        before_hash: str | None = None,
        after_hash: str | None = None,
        result: str = "",
    ) -> str:
        audit_id = f"au_{uuid4().hex[:10]}"
        self._save(
            AuditRow(
                id=audit_id,
                time=utc_now(),
                actor=actor,
                action=action,
                workflow_id=workflow_id,
                patch_id=patch_id,
                before_hash=before_hash,
                after_hash=after_hash,
                result=result,
            )
        )
        return audit_id

    def list_audit(self, workflow_id: str | None = None) -> list[AuditEntry]:
        with Session(self.engine) as session:
            rows = session.exec(select(AuditRow)).all()
        if workflow_id:
            rows = [row for row in rows if row.workflow_id == workflow_id]
        rows.sort(key=lambda row: row.time)
        return [
            AuditEntry(
                id=row.id,
                time=row.time,
                actor=row.actor,
                action=row.action,
                workflow_id=row.workflow_id,
                patch_id=row.patch_id,
                before_hash=row.before_hash,
                after_hash=row.after_hash,
                result=row.result,
            )
            for row in rows
        ]

    # -- backups ------------------------------------------------------------------
    def save_backup(self, workflow_id: str, version_marker: str, path: str) -> str:
        backup_id = f"bk_{uuid4().hex[:10]}"
        self._save(
            BackupRow(
                id=backup_id,
                workflow_id=workflow_id,
                version_marker=version_marker,
                path=path,
                created_at=utc_now(),
            )
        )
        return backup_id

    def get_backup(self, backup_id: str) -> dict | None:
        row = self._get_one(BackupRow, backup_id)
        if row is None:
            return None
        return {
            "id": row.id,
            "workflow_id": row.workflow_id,
            "version_marker": row.version_marker,
            "path": row.path,
            "created_at": row.created_at,
        }

    # -- snapshots ----------------------------------------------------------------
    def save_snapshot(self, kind: str, name: str, payload: dict) -> str:
        snapshot_id = f"sn_{uuid4().hex[:10]}"
        self._save(
            SnapshotRow(
                id=snapshot_id,
                kind=kind,
                name=name,
                payload=_dumps(payload),
                created_at=utc_now(),
            )
        )
        return snapshot_id

    def get_snapshot(self, name: str) -> dict | None:
        with Session(self.engine) as session:
            rows = session.exec(select(SnapshotRow).where(SnapshotRow.name == name)).all()
        if not rows:
            return None
        rows.sort(key=lambda row: row.created_at)
        return json.loads(rows[-1].payload)

    # -- write results ------------------------------------------------------------
    def save_write_result(self, payload: dict) -> str:
        write_id = f"wr_{uuid4().hex[:10]}"
        self._save(
            WriteResultRow(id=write_id, payload=_dumps(payload), created_at=utc_now())
        )
        return write_id
