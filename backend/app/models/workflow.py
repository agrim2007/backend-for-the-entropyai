"""Workflow, execution and trace models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class NodeRun(BaseModel):
    node_name: str
    node_type: str
    status: str = "success"
    start_ms: int = 0
    duration_ms: int = 0
    retries: int = 0
    output: dict | None = None
    error: str | None = None


class Trace(BaseModel):
    execution_id: str
    workflow_id: str
    workflow_version_id: str | None = None
    started_at: str = ""
    status: str = "success"
    duration_ms: int = 0
    cost_inr: float | None = None
    node_runs: list[NodeRun] = Field(default_factory=list)
    trigger_input: dict = Field(default_factory=dict)
    version_matches: bool = True
    has_node_outputs: bool = True


class ExecutionMeta(BaseModel):
    id: str
    workflow_id: str
    status: str = "success"
    started_at: str = ""
    duration_ms: int = 0


class GraphEdgeLike(BaseModel):
    node: str
    type: str = "main"
    index: int = 0
