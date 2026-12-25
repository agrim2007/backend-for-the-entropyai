"""Patch generation from findings: DEDUPE and CONSOLIDATE operations."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.errors import PatchApplyError
from app.graph import cycle_nodes, version_marker
from app.models.core import Finding, FindingType
from app.models.patch import Patch, PatchOp
from app.patches.ops import apply_patch_ops, validate_patched_workflow


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def new_patch_id() -> str:
    """Generate a short unique patch identifier."""
    return f"p_{uuid4().hex[:10]}"


def aggregation_context(workflow: dict) -> dict:
    """Find the aggregation/scoring config on a workflow's side-effect node (if any)."""
    for node in workflow.get("nodes", []):
        params = node.get("parameters") or {}
        if isinstance(params.get("scoring"), dict):
            return params
    return {}


def build_patch(
    workflow: dict,
    findings: list[Finding],
    strategy: str = "consolidate",
    merge_groups: list[list[str]] | None = None,
    patch_id: str | None = None,
    attempt: int = 1,
    parent_patch_id: str | None = None,
    description: str = "",
) -> Patch:
    """Build and validate a patch from findings; merge_groups overrides the default merge sets."""
    ops: list[PatchOp] = []
    loop_nodes = set(cycle_nodes(workflow))

    # DEDUPE: remove duplicate LLM nodes and redirect to the surviving node.
    for finding in findings:
        if finding.type != FindingType.DUPLICATE_LLM or len(finding.nodes) < 2:
            continue
        if any(name in loop_nodes for name in finding.nodes):
            continue
        survivor, duplicates = finding.nodes[0], finding.nodes[1:]
        for duplicate in duplicates:
            if survivor not in [node["name"] for node in workflow.get("nodes", [])]:
                continue
            ops.append(PatchOp(op="remove_node", node=duplicate, redirect_to=survivor))
            ops.append(PatchOp(op="rewrite_refs", **{"from": duplicate, "to": survivor}))

    # CONSOLIDATE: merge related LLM nodes into one structured call (loop nodes stay untouched).
    if strategy == "consolidate":
        groups = merge_groups
        if groups is None:
            groups = [
                list(finding.nodes)
                for finding in findings
                if finding.type == FindingType.MERGE_CANDIDATE and len(finding.nodes) >= 2
            ]
        existing = {node["name"] for node in workflow.get("nodes", [])}
        for group in groups:
            members = [name for name in group if name in existing and name not in loop_nodes]
            if len(members) < 2:
                continue
            new_name = "+".join(members)
            ops.append(PatchOp(op="merge_llm_nodes", nodes=members, new_name=new_name))
            for member in members:
                ops.append(PatchOp(op="rewrite_refs", **{"from": member, "to": new_name}))

    existing_names = {node["name"] for node in workflow.get("nodes", [])}
    handled_removals = {
        op.node for op in ops if op.op == "remove_node" and op.node is not None
    }
    for finding in findings:
        fix = finding.suggested_fix or {}
        fix_type = fix.get("type")
        if finding.type in (
            FindingType.DUPLICATE_LLM,
            FindingType.DUPLICATE_HTTP,
            FindingType.REDUNDANT_SET,
        ) and fix.get("remove"):
            keep = fix.get("keep") or (finding.nodes[0] if finding.nodes else None)
            if keep not in existing_names:
                continue
            allow_loop = finding.type == FindingType.REDUNDANT_SET
            for duplicate in fix.get("remove") or []:
                if duplicate == keep or duplicate in handled_removals:
                    continue
                if duplicate not in existing_names:
                    continue
                if not allow_loop and duplicate in loop_nodes:
                    continue
                ops.append(PatchOp(op="remove_node", node=duplicate, redirect_to=keep))
                handled_removals.add(duplicate)
        elif finding.type == FindingType.DEAD_NODE and fix_type == "REMOVE_DEAD":
            node_name = fix.get("node")
            if (
                node_name
                and node_name in existing_names
                and node_name not in handled_removals
                and node_name not in loop_nodes
            ):
                ops.append(PatchOp(op="remove_node", node=node_name))
                handled_removals.add(node_name)
        elif fix_type == "FIX_SECRET":
            node_name = fix.get("node")
            if node_name in handled_removals:
                continue
            if node_name in existing_names and fix.get("path"):
                ops.append(
                    PatchOp(
                        op="set_param",
                        node=node_name,
                        path=list(fix.get("path") or []),
                        value=fix.get("value"),
                    )
                )
        elif fix_type == "FIX_EXPRESSION":
            node_name = fix.get("node")
            if node_name in handled_removals:
                continue
            if node_name in existing_names and fix.get("from") and fix.get("to"):
                ops.append(
                    PatchOp(
                        op="replace_in_params",
                        node=node_name,
                        **{"from": fix.get("from"), "to": fix.get("to")},
                    )
                )
    patch_type = "CONSOLIDATE" if any(op.op == "merge_llm_nodes" for op in ops) else "DEDUPE"
    risks: list[str] = []
    if patch_type == "CONSOLIDATE":
        risks.append(
            "Behavior change: merged LLM call returns combined fields; replay must confirm equivalent results."
        )
        risks.append("A merged prompt can reduce accuracy on nuanced fields.")
    if patch_type == "DEDUPE" or any(op.op == "remove_node" for op in ops):
        risks.append(
            "Consumers of removed nodes are redirected to the surviving node; expression rewrite is checked for dangling refs."
        )
    if any(op.op == "rewrite_refs" for op in ops):
        risks.append("Expression references are rewritten; replay verifies behavior after the rename.")
    if not ops:
        risks.append("No structural operations were generated from the current findings.")

    patch = Patch(
        patch_id=patch_id or new_patch_id(),
        type=patch_type,
        base_version=version_marker(workflow),
        ops=ops,
        risks=risks,
        description=description
        or f"{patch_type} patch with {len(ops)} operations",
        attempt=attempt,
        parent_patch_id=parent_patch_id,
        created_at=_now(),
    )
    if patch.ops:
        patched = apply_patch_ops(workflow, patch.ops)
        validate_patched_workflow(patched)
    return patch


def aggressive_groups(findings: list[Finding]) -> list[list[str]]:
    """Return the default (maximum-savings) merge groups from MERGE_CANDIDATE findings."""
    return [
        list(finding.nodes)
        for finding in findings
        if finding.type == FindingType.MERGE_CANDIDATE and len(finding.nodes) >= 2
    ]


def propose_patch(
    workflow: dict,
    findings: list[Finding],
    strategy: str = "consolidate",
) -> Patch:
    """Propose the initial patch: DEDUPE plus the aggressive CONSOLIDATE groups."""
    if strategy == "dedupe":
        return build_patch(
            workflow,
            findings,
            strategy="dedupe",
            description="Remove duplicate LLM node(s) and redirect references",
        )
    return build_patch(
        workflow,
        findings,
        strategy="consolidate",
        merge_groups=aggressive_groups(findings),
        description="Remove duplicates and consolidate related LLM evaluations into one call",
    )


__all__ = [
    "aggressive_groups",
    "aggregation_context",
    "build_patch",
    "new_patch_id",
    "propose_patch",
    "PatchApplyError",
]
