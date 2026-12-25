"""Replay, repair, validator and API request/response models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.models.core import Finding, ScoreBreakdown
from app.models.patch import Patch


class Fixture(BaseModel):
    id: str
    split: Literal["repair", "heldout", "fairness"]
    source: Literal["real", "synthetic"]
    input: dict = Field(default_factory=dict)
    old_output: dict = Field(default_factory=dict)
    old_side_effects: list[dict] = Field(default_factory=list)
    node_outputs: dict = Field(default_factory=dict)
    meta: dict = Field(default_factory=dict)
    pair_id: str | None = None
    label: str = ""


class FixtureResult(BaseModel):
    fixture_id: str
    passed: bool
    score_delta: float | None = None
    reasons: list[str] = Field(default_factory=list)
    diverging_fields: list[str] = Field(default_factory=list)
    old_output: dict = Field(default_factory=dict)
    new_output: dict = Field(default_factory=dict)
    old_score: float | None = None
    new_score: float | None = None
    old_decision: str | None = None
    new_decision: str | None = None
    schema_valid: bool = True
    side_effects_ok: bool = True
    errors: list[str] = Field(default_factory=list)


class ReplayOutcome(BaseModel):
    patch_id: str
    mode: str = "mock"
    split: str = "all"
    total: int = 0
    passed: int = 0
    failed: int = 0
    results: list[FixtureResult] = Field(default_factory=list)
    status: Literal["PASSED", "FAILED"] = "FAILED"
    variance_report: dict = Field(default_factory=dict)

    @property
    def all_passed(self) -> bool:
        return self.total > 0 and self.failed == 0

    @property
    def failures(self) -> list[FixtureResult]:
        return [r for r in self.results if not r.passed]


class ReplayRunResponse(BaseModel):
    run_id: str
    patch_id: str
    split: str = "all"
    mode: str = "mock"
    status: Literal["REPLAYING", "PASSED", "FAILED"] = "REPLAYING"
    progress: int = 0
    total: int = 0
    passed: int = 0
    failed: int = 0
    results: list[FixtureResult] = Field(default_factory=list)
    created_at: str = ""
    finished_at: str | None = None


class ReplayRequest(BaseModel):
    patch_id: str
    split: Literal["repair", "heldout", "all"] = "all"
    mode: Literal["mock", "live"] | None = None


class RepairAttemptRecord(BaseModel):
    attempt: int
    patch: Patch
    repair_passed: int
    repair_total: int
    passed: bool = False
    failures: list[FixtureResult] = Field(default_factory=list)
    results: list[FixtureResult] = Field(default_factory=list)
    heldout_passed: int | None = None
    heldout_total: int | None = None
    outcome: Literal["PASSED", "FAILED"] = "FAILED"
    repairer: str = ""


class FairnessPairResult(BaseModel):
    pair_id: str
    fixture_a: str
    fixture_b: str
    score_a: float
    score_b: float
    score_delta: float
    decision_a: str
    decision_b: str
    decision_equal: bool
    passed: bool


class FairnessSummary(BaseModel):
    total: int
    passed: int
    pairs: list[FairnessPairResult] = Field(default_factory=list)
    tolerance: float = 2.0
    label: str = "Checked on synthetic pairs"


class RepairRunRequest(BaseModel):
    workflow_id: str
    analysis_id: str | None = None
    strategy: Literal["consolidate", "dedupe"] = "consolidate"
    max_attempts: int | None = None


class RepairRunResponse(BaseModel):
    run_id: str
    workflow_id: str
    status: Literal["REPLAYING", "PASSED", "FAILED"] = "REPLAYING"
    final: Literal["PASSED", "FAILED"] | None = None
    final_reason: str = ""
    patch: Patch | None = None
    candidate_workflow: dict | None = None
    attempts: list[RepairAttemptRecord] = Field(default_factory=list)
    repair_summary: ReplayOutcome | None = None
    heldout_summary: ReplayOutcome | None = None
    fairness: FairnessSummary | None = None
    score_before: ScoreBreakdown | None = None
    score_after: ScoreBreakdown | None = None
    report: dict = Field(default_factory=dict)
    created_at: str = ""
    finished_at: str | None = None


class ValidatorCaseResult(BaseModel):
    id: str
    name: str
    category: str
    description: str
    caught: bool
    caught_by: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class ValidatorRunResponse(BaseModel):
    run_id: str
    total: int
    caught: int
    details: list[ValidatorCaseResult] = Field(default_factory=list)
    workflow_id: str = ""
    created_at: str = ""


class ApprovalRequest(BaseModel):
    approved_by: str
    write_mode: Literal["A", "B"] = "A"


class RejectRequest(BaseModel):
    reason: str = ""
    rejected_by: str = "human"


class AnalyzeRequest(BaseModel):
    workflow_id: str
    target_cost_inr: float | None = None
    target_latency_s: float | None = None


class PatchProposalRequest(BaseModel):
    workflow_id: str | None = None
    analysis_id: str | None = None
    strategy: Literal["consolidate", "dedupe"] = "consolidate"


class ApplyRequest(BaseModel):
    approval_id: str
    mode: Literal["A", "B"] | None = None
    actor: str = "human"


class AnalysisSummary(BaseModel):
    analysis_id: str
    workflow_id: str
    workflow_name: str
    score: ScoreBreakdown | None = None
    findings: list[Finding] = Field(default_factory=list)
