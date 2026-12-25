"""Core analysis models: enums, findings, score breakdowns, analysis results."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class FindingType(StrEnum):
    DUPLICATE_LLM = "DUPLICATE_LLM"
    MERGE_CANDIDATE = "MERGE_CANDIDATE"
    RETRY_HEAVY = "RETRY_HEAVY"
    HIDDEN_DEPENDENCY = "HIDDEN_DEPENDENCY"
    DEAD_NODE = "DEAD_NODE"
    DUPLICATE_HTTP = "DUPLICATE_HTTP"
    DUPLICATE_ACTION = "DUPLICATE_ACTION"
    REDUNDANT_SET = "REDUNDANT_SET"
    HARDCODED_SECRET = "HARDCODED_SECRET"
    BROKEN_EXPRESSION = "BROKEN_EXPRESSION"
    FIELD_NAME_TYPO = "FIELD_NAME_TYPO"
    MULTIPLE_TRIGGERS = "MULTIPLE_TRIGGERS"
    UNSAFE_LOOP = "UNSAFE_LOOP"


class Status(StrEnum):
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    PROPOSED = "PROPOSED"
    REPLAYING = "REPLAYING"
    FAILED = "FAILED"
    PASSED = "PASSED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    APPLIED = "APPLIED"
    ROLLED_BACK = "ROLLED_BACK"
    ABORTED_STALE = "ABORTED_STALE"


class WorkflowMeta(BaseModel):
    id: str
    name: str
    active: bool = False
    version_marker: str = ""
    node_count: int = 0
    updated_at: str | None = None


class TraceMetrics(BaseModel):
    executions_fetched: int = 0
    executions_used: int = 0
    executions_ignored: int = 0
    runs_with_retry: int = 0
    total_retries: int = 0
    retry_rate: float | None = None
    median_cost_inr: float | None = None
    median_latency_s: float | None = None
    node_median_duration_s: dict[str, float] = Field(default_factory=dict)
    node_retry_counts: dict[str, int] = Field(default_factory=dict)
    node_exec_counts: dict[str, int] = Field(default_factory=dict)


class Finding(BaseModel):
    id: str
    type: FindingType
    severity: Literal["high", "medium", "low"] = "medium"
    confidence: Literal["high", "medium", "low"] = "medium"
    nodes: list[str] = Field(default_factory=list)
    evidence: dict = Field(default_factory=dict)
    explanation: str = ""
    what: str = ""
    problem: str = ""
    proposed_fix: str = ""
    risk: str = ""
    suggested_fix: dict = Field(default_factory=dict)


class ScoreBreakdown(BaseModel):
    R: float | None = None
    F: float | None = None
    C: float | None = None
    L: float | None = None
    M: float | None = None
    score: float = 0.0
    band: Literal["green", "yellow", "red"] = "green"
    metrics: dict = Field(default_factory=dict)


class GraphNode(BaseModel):
    id: str
    name: str
    type: str
    category: Literal["trigger", "llm", "side_effect", "logic"] = "logic"
    parameters: dict = Field(default_factory=dict)
    debt: Literal["red", "yellow", "green"] = "green"
    findings: list[str] = Field(default_factory=list)


class GraphEdge(BaseModel):
    source: str
    target: str


class AnalysisResponse(BaseModel):
    analysis_id: str
    workflow_id: str
    workflow_name: str
    scope_status: Literal["OK", "OUT_OF_SCOPE"] = "OK"
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    score: ScoreBreakdown | None = None
    runs_used: int = 0
    runs_ignored: int = 0
    trace_source: str = ""
    source_mode: str = "file"
    replay_mode: str = "mock"
    version_marker: str = ""
    created_at: str = ""
    loop_nodes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WorkflowDetailResponse(BaseModel):
    workflow_id: str
    name: str = ""
    version_marker: str = ""
    scope_status: Literal["OK", "OUT_OF_SCOPE"] = "OK"
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    score: ScoreBreakdown | None = None
    findings: list[Finding] = Field(default_factory=list)
    trace_source: str = ""
    source_mode: str = "file"
    created_at: str = ""
    loop_nodes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ConnectResponse(BaseModel):
    connected: bool
    source_mode: str
    trace_mode: str
    replay_mode: str
    workflow_count: int = 0
    message: str = ""


class AuditEntry(BaseModel):
    id: str
    time: str
    actor: str
    action: str
    workflow_id: str
    patch_id: str | None = None
    before_hash: str | None = None
    after_hash: str | None = None
    result: str
