"""Patch operations applied to a workflow JSON copy in memory."""

from __future__ import annotations

import copy
from typing import Any

from app.errors import PatchApplyError
from app.graph import (
    dangling_references,
    is_llm_node,
    is_side_effect_node,
    rewrite_refs_in_text,
)
from app.models.patch import PatchOp


def _edges(workflow: dict) -> list[tuple[str, str]]:
    edges: list[tuple[str, str]] = []
    for source, outputs in (workflow.get("connections") or {}).items():
        for branch in (outputs or {}).get("main", []) or []:
            for edge in branch or []:
                target = edge.get("node")
                if target:
                    edges.append((source, target))
    return edges


def _rebuild_connections(workflow: dict, edges: list[tuple[str, str]]) -> None:
    names = {node["name"] for node in workflow.get("nodes", [])}
    grouped: dict[str, list[str]] = {}
    for source, target in edges:
        if source not in names or target not in names:
            continue
        targets = grouped.setdefault(source, [])
        if target not in targets:
            targets.append(target)
    workflow["connections"] = {
        source: {"main": [[{"node": target, "type": "main", "index": 0} for target in targets]]}
        for source, targets in grouped.items()
    }


def _find_node(workflow: dict, name: str) -> dict | None:
    for node in workflow.get("nodes", []):
        if node["name"] == name:
            return node
    return None


def remove_node(workflow: dict, name: str, redirect_to: str | None = None) -> None:
    """Remove a node and redirect its incoming edges to redirect_to (if given)."""
    node = _find_node(workflow, name)
    if node is None:
        raise PatchApplyError(f"remove_node: node '{name}' does not exist")
    if redirect_to is not None and _find_node(workflow, redirect_to) is None:
        raise PatchApplyError(f"remove_node: redirect target '{redirect_to}' does not exist")
    workflow["nodes"] = [n for n in workflow["nodes"] if n["name"] != name]
    new_edges: list[tuple[str, str]] = []
    for source, target in _edges(workflow):
        if source == name:
            continue
        if target == name:
            if redirect_to is not None:
                new_edges.append((source, redirect_to))
        else:
            new_edges.append((source, target))
    _rebuild_connections(workflow, new_edges)


def rewrite_refs(workflow: dict, old: str, new: str) -> None:
    """Rewrite all $node["old"] expression references to $node["new"]."""
    if not old or not new:
        raise PatchApplyError("rewrite_refs: 'from' and 'to' are required")
    if _find_node(workflow, new) is None:
        raise PatchApplyError(f"rewrite_refs: target node '{new}' does not exist")
    for node in workflow.get("nodes", []):
        node["parameters"] = _rewrite_value(node.get("parameters", {}), old, new)


def _rewrite_value(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str):
        return rewrite_refs_in_text(value, old, new)
    if isinstance(value, dict):
        return {key: _rewrite_value(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [_rewrite_value(item, old, new) for item in value]
    return value


def merge_llm_nodes(workflow: dict, names: list[str], new_name: str) -> None:
    """Merge LLM nodes into one node whose prompt combines the members' prompts and schemas."""
    if not names or len(names) < 2:
        raise PatchApplyError("merge_llm_nodes: at least two nodes are required")
    if not new_name:
        raise PatchApplyError("merge_llm_nodes: new_name is required")
    members = [_find_node(workflow, name) for name in names]
    if any(member is None for member in members):
        missing = [name for name, member in zip(names, members, strict=True) if member is None]
        raise PatchApplyError(f"merge_llm_nodes: nodes do not exist: {missing}")
    if any(not is_llm_node(member) for member in members if member is not None):
        raise PatchApplyError("merge_llm_nodes: only LLM nodes can be merged")
    if any(is_side_effect_node(member) for member in members if member is not None):
        raise PatchApplyError("merge_llm_nodes: side-effect nodes cannot be merged")
    if _find_node(workflow, new_name) is not None:
        raise PatchApplyError(f"merge_llm_nodes: node '{new_name}' already exists")

    first = members[0]
    assert first is not None
    params_first = first.get("parameters") or {}
    sections: list[str] = []
    schema: dict[str, Any] = {}
    for member in members:
        assert member is not None
        member_params = member.get("parameters") or {}
        text = member_params.get("text", "")
        sections.append(f"### {member['name']}\n{text}")
        member_schema = member_params.get("response_schema")
        if isinstance(member_schema, dict):
            schema.update(member_schema)
    combined_text = (
        "Run the following evaluations in one call and return one JSON object containing all "
        "requested fields.\n\n" + "\n\n".join(sections)
    )
    merged_params = {
        "task": params_first.get("task", "evaluate"),
        "text": combined_text,
        "model": params_first.get("model"),
        "temperature": params_first.get("temperature"),
        "response_schema": schema,
        "merged_from": list(names),
    }
    merged_node = {
        "id": f"merged_{new_name}",
        "name": new_name,
        "type": first.get("type", ""),
        "position": first.get("position", [0, 0]),
        "parameters": merged_params,
    }
    retry_any = any(bool(member.get("retryOnFail")) for member in members if member is not None)
    if retry_any:
        merged_node["retryOnFail"] = True

    edges = _edges(workflow)
    members_set = set(names)
    predecessors = [source for source, target in edges if target in members_set and source not in members_set]
    successors = [target for source, target in edges if source in members_set and target not in members_set]
    remaining_nodes = [node for node in workflow["nodes"] if node["name"] not in members_set]
    insert_at = next(
        (index for index, node in enumerate(workflow["nodes"]) if node["name"] == names[0]),
        len(workflow["nodes"]),
    )
    remaining_nodes.insert(min(insert_at, len(remaining_nodes)), merged_node)
    workflow["nodes"] = remaining_nodes

    new_edges: list[tuple[str, str]] = [
        (source, target)
        for source, target in edges
        if source not in members_set and target not in members_set
    ]
    for source in predecessors:
        new_edges.append((source, new_name))
    for target in successors:
        new_edges.append((new_name, target))
    if not predecessors and not successors:
        raise PatchApplyError("merge_llm_nodes: merged nodes are not connected to the graph")
    _rebuild_connections(workflow, new_edges)


def apply_patch_ops(workflow: dict, ops: list[PatchOp]) -> dict:
    """Apply a list of patch operations to a deep copy of the workflow and return it."""
    patched = copy.deepcopy(workflow)
    for op in ops:
        if op.op == "remove_node":
            if not op.node:
                raise PatchApplyError("remove_node: 'node' is required")
            remove_node(patched, op.node, op.redirect_to)
        elif op.op == "merge_llm_nodes":
            if not op.nodes or not op.new_name:
                raise PatchApplyError("merge_llm_nodes: 'nodes' and 'new_name' are required")
            merge_llm_nodes(patched, op.nodes, op.new_name)
        elif op.op == "rewrite_refs":
            if not op.from_ or not op.to:
                raise PatchApplyError("rewrite_refs: 'from' and 'to' are required")
            rewrite_refs(patched, op.from_, op.to)
        else:
            raise PatchApplyError(f"Unsupported patch operation: {op.op}")
    return patched


def validate_patched_workflow(workflow: dict) -> None:
    """Raise PatchApplyError when any expression reference points at a missing node."""
    dangling = dangling_references(workflow)
    if dangling:
        raise PatchApplyError(
            "Patched workflow has dangling references",
            details={"dangling": dangling[:10], "count": len(dangling)},
        )


def apply_patch_to_original(original: dict, ops: list[PatchOp]) -> dict:
    """Apply ops to the freshly fetched original workflow (never to a redacted copy)."""
    patched = apply_patch_ops(original, ops)
    validate_patched_workflow(patched)
    return patched
