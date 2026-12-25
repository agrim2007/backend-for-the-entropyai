"""Pull request, approval, apply, audit and sandbox models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.models.core import ScoreBreakdown
from app.models.patch import Patch
from app.models.replay import FairnessSummary, ReplayOutcome


class PullRequestModel(BaseModel):
    pr_id: str
    workflow_id: str
    workflow_name: str = ""
    analysis_id: str = ""
    patch: Patch
    score_before: ScoreBreakdown
    score_after: ScoreBreakdown
    replay_summary: ReplayOutcome
    heldout_summary: ReplayOutcome
    fairness: FairnessSummary | None = None
    validator_caught: int | None = None
    validator_total: int | None = None
    validator_run_id: str | None = None
    status: str = "PASSED"
    created_at: str = ""
    risks: list[str] = Field(default_factory=list)
    metrics_before: dict = Field(default_factory=dict)
    metrics_after: dict = Field(default_factory=dict)
    repair_attempts: list[dict] = Field(default_factory=list)
    final_reason: str = ""
    approval_id: str | None = None
    apply_result: dict = Field(default_factory=dict)


class ApprovalModel(BaseModel):
    approval_id: str
    pr_id: str
    patch_id: str
    approved_by: str
    decision: Literal["approved", "rejected"] = "approved"
    reason: str = ""
    write_mode: str = "A"
    created_at: str = ""


class ApplyResult(BaseModel):
    mode: str
    target_workflow_id: str
    source_mode: str
    verified: bool = True
    before_hash: str = ""
    after_hash: str = ""
    backup_id: str = ""
    audit_id: str = ""
    target_name: str = ""
    active: bool = False
    rolled_back: bool = False
    created_at: str = ""


class ReportResponse(BaseModel):
    pr_id: str
    report: dict = Field(default_factory=dict)
    html: str = ""
    generated_at: str = ""


class SandboxRequest(BaseModel):
    workflow_id: str | None = None
    analysis_id: str | None = None
    action: Literal["remove_node", "merge_nodes"] = "remove_node"
    target_nodes: list[str] = Field(default_factory=list)


class SandboxEstimate(BaseModel):
    action: str
    target_nodes: list[str]
    llm_calls_before: int
    llm_calls_after: int
    score_before: float
    score_after: float
    band_before: str
    band_after: str
    cost_per_run_before: float
    cost_per_run_after: float
    cost_per_month_before: float
    cost_per_month_after: float
    warnings: list[str] = Field(default_factory=list)
    label: str = "Estimated, not tested"
    note: str = "Formula-based estimate on a graph copy. Not replayed and not sufficient to approve."
