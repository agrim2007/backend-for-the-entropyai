"""SQLite/SQLModel tables. Only redacted data is stored; originals live in the backup folder."""

from __future__ import annotations

from sqlmodel import Field, SQLModel


class AnalysisRow(SQLModel, table=True):
    __tablename__ = "analyses"

    id: str = Field(primary_key=True)
    workflow_id: str = ""
    payload: str = "{}"
    created_at: str = ""


class PatchRow(SQLModel, table=True):
    __tablename__ = "patches"

    id: str = Field(primary_key=True)
    workflow_id: str = ""
    analysis_id: str = ""
    status: str = "PROPOSED"
    payload: str = "{}"
    created_at: str = ""


class ReplayRunRow(SQLModel, table=True):
    __tablename__ = "replay_runs"

    id: str = Field(primary_key=True)
    patch_id: str = ""
    status: str = "REPLAYING"
    payload: str = "{}"
    created_at: str = ""


class RepairRunRow(SQLModel, table=True):
    __tablename__ = "repair_runs"

    id: str = Field(primary_key=True)
    workflow_id: str = ""
    status: str = "REPLAYING"
    payload: str = "{}"
    created_at: str = ""


class ValidatorRunRow(SQLModel, table=True):
    __tablename__ = "validator_runs"

    id: str = Field(primary_key=True)
    payload: str = "{}"
    created_at: str = ""


class PullRequestRow(SQLModel, table=True):
    __tablename__ = "pull_requests"

    id: str = Field(primary_key=True)
    workflow_id: str = ""
    patch_id: str = ""
    status: str = "PASSED"
    payload: str = "{}"
    created_at: str = ""


class ApprovalRow(SQLModel, table=True):
    __tablename__ = "approvals"

    id: str = Field(primary_key=True)
    pr_id: str = ""
    patch_id: str = ""
    payload: str = "{}"
    created_at: str = ""


class AuditRow(SQLModel, table=True):
    __tablename__ = "audit_log"

    id: str = Field(primary_key=True)
    time: str = ""
    actor: str = ""
    action: str = ""
    workflow_id: str = ""
    patch_id: str | None = None
    before_hash: str | None = None
    after_hash: str | None = None
    result: str = ""


class BackupRow(SQLModel, table=True):
    __tablename__ = "backups"

    id: str = Field(primary_key=True)
    workflow_id: str = ""
    version_marker: str = ""
    path: str = ""
    created_at: str = ""


class SnapshotRow(SQLModel, table=True):
    __tablename__ = "snapshots"

    id: str = Field(primary_key=True)
    kind: str = ""
    name: str = ""
    payload: str = "{}"
    created_at: str = ""


class WriteResultRow(SQLModel, table=True):
    __tablename__ = "write_results"

    id: str = Field(primary_key=True)
    payload: str = "{}"
    created_at: str = ""
