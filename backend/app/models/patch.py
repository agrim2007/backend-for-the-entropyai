"""Patch models: operations, patches, proposal responses."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.core import ScoreBreakdown


class PatchOpType(str):
    REMOVE_NODE = "remove_node"
    MERGE_LLM_NODES = "merge_llm_nodes"
    REWRITE_REFS = "rewrite_refs"


class PatchType(str):
    DEDUPE = "DEDUPE"
    CONSOLIDATE = "CONSOLIDATE"


class PatchOp(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    op: Literal[
        "remove_node",
        "merge_llm_nodes",
        "rewrite_refs",
        "set_param",
        "replace_in_params",
        "remove_edge",
    ]
    node: str | None = None
    nodes: list[str] | None = None
    new_name: str | None = None
    redirect_to: str | None = None
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    path: list[Any] | None = None
    value: Any | None = None


class Patch(BaseModel):
    patch_id: str
    type: Literal["DEDUPE", "CONSOLIDATE"]
    base_version: str
    ops: list[PatchOp] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    description: str = ""
    attempt: int = 1
    parent_patch_id: str | None = None
    created_at: str = ""


class ProposePatchResponse(BaseModel):
    patch: Patch
    analysis_id: str
    score_before: ScoreBreakdown
    score_after: ScoreBreakdown
    llm_calls_before: int
    llm_calls_after: int
    cost_per_run_before: float
    cost_per_run_after: float
    label: str = "Estimated, not tested"
