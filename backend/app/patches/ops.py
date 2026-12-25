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
    """Remove a node, redirecting its incoming edges and preserving all connection types."""
    node = _find_node(workflow, name)
    if node is None:
        raise PatchApplyError(f"remove_node: node '{name}' does not exist")
    if redirect_to is not None:
        if redirect_to == name:
            raise PatchApplyError("remove_node: redirect target cannot be the removed node")
        if _find_node(workflow, redirect_to) is None:
            raise PatchApplyError(f"remove_node: redirect target '{redirect_to}' does not exist")
    connections = workflow.get("connections") or {}
    outgoing = connections.get(name) or {}
    rebuilt: dict[str, dict] = {}
    for source, outputs in connections.items():
        if source == name:
            continue
        rebuilt_outputs: dict[str, Any] = {}
        for conn_type, branches in (outputs or {}).items():
            if not isinstance(branches, list):
                rebuilt_outputs[conn_type] = branches
                continue
            new_branches = []
            for branch in branches:
                if not isinstance(branch, list):
                    new_branches.append(branch)
                    continue
                new_branch = []
                branch_targets = {
                    edge.get("node")
                    for edge in branch
                    if isinstance(edge, dict)
                }
                for edge in branch:
                    if isinstance(edge, dict) and edge.get("node") == name:
                        if (
                            redirect_to is not None
                            and source != redirect_to
                            and redirect_to not in branch_targets
                        ):
                            new_branch.append({**edge, "node": redirect_to})
                            branch_targets.add(redirect_to)
                    else:
                        new_branch.append(edge)
                new_branches.append(new_branch)
            rebuilt_outputs[conn_type] = new_branches
        rebuilt[source] = rebuilt_outputs
    if redirect_to is not None:
        dest = rebuilt.setdefault(redirect_to, {})
        for conn_type, branches in (outgoing or {}).items():
            if not isinstance(branches, list):
                continue
            existing = dest.get(conn_type)
            if not isinstance(existing, list) or not existing:
                existing = [[]]
            existing_nodes = {
                edge.get("node")
                for branch in existing
                if isinstance(branch, list)
                for edge in branch
                if isinstance(edge, dict)
            }
            for branch in branches:
                if not isinstance(branch, list):
                    continue
                for edge in branch:
                    if (
                        isinstance(edge, dict)
                        and edge.get("node")
                        and edge.get("node") not in (name, redirect_to)
                        and edge.get("node") not in existing_nodes
                    ):
                        existing[0].append({**edge})
                        existing_nodes.add(edge.get("node"))
            dest[conn_type] = existing
    workflow["nodes"] = [item for item in workflow["nodes"] if item["name"] != name]
    workflow["connections"] = rebuilt


def set_param(workflow: dict, node: str, path: list[Any], value: Any) -> None:
    """Set a nested parameter value on a node."""
    if not node or not path:
        raise PatchApplyError("set_param: 'node' and 'path' are required")
    target = _find_node(workflow, node)
    if target is None:
        raise PatchApplyError(f"set_param: node '{node}' does not exist")
    container: Any = target.setdefault("parameters", {})
    for key in path[:-1]:
        index: Any = int(key) if isinstance(container, list) else key
        if isinstance(container, list):
            if index >= len(container) or index < 0:
                raise PatchApplyError(f"set_param: invalid list index {index}")
            container = container[index]
        else:
            if key not in container or not isinstance(container[key], (dict, list)):
                container[key] = {}
            container = container[key]
    last: Any = path[-1]
    if isinstance(container, list):
        index = int(last)
        if index >= len(container) or index < 0:
            raise PatchApplyError(f"set_param: invalid list index {index}")
        container[index] = value
    else:
        container[last] = value


def replace_in_params(workflow: dict, node: str, old: str, new: str) -> None:
    """Replace a substring in every string parameter of a node."""
    if not node or not old or not new:
        raise PatchApplyError("replace_in_params: 'node', 'from' and 'to' are required")
    target = _find_node(workflow, node)
    if target is None:
        raise PatchApplyError(f"replace_in_params: node '{node}' does not exist")

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return value.replace(old, new)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    target["parameters"] = walk(target.get("parameters", {}))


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


def remove_edge(workflow: dict, source: str, target: str) -> None:
    """Remove one edge (all connection types) between source and target."""
    if not source or not target:
        raise PatchApplyError("remove_edge: 'from' and 'to' are required")
    connections = workflow.get("connections") or {}
    outputs = connections.get(source)
    if not isinstance(outputs, dict):
        raise PatchApplyError(f"remove_edge: source node '{source}' has no connections")
    removed = False
    updated: dict[str, Any] = {}
    for conn_type, branches in outputs.items():
        if not isinstance(branches, list):
            updated[conn_type] = branches
            continue
        new_branches = []
        for branch in branches:
            if not isinstance(branch, list):
                new_branches.append(branch)
                continue
            filtered = [
                edge
                for edge in branch
                if not (isinstance(edge, dict) and edge.get("node") == target)
            ]
            if len(filtered) != len(branch):
                removed = True
            new_branches.append(filtered)
        updated[conn_type] = new_branches
    if not removed:
        raise PatchApplyError(f"remove_edge: no edge {source} -> {target}")
    connections[source] = updated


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
        elif op.op == "set_param":
            if not op.node or not op.path:
                raise PatchApplyError("set_param: 'node' and 'path' are required")
            set_param(patched, op.node, op.path, op.value)
        elif op.op == "replace_in_params":
            if not op.node or not op.from_ or not op.to:
                raise PatchApplyError("replace_in_params: 'node', 'from' and 'to' are required")
            replace_in_params(patched, op.node, op.from_, op.to)
        elif op.op == "remove_edge":
            if not op.from_ or not op.to:
                raise PatchApplyError("remove_edge: 'from' and 'to' are required")
            remove_edge(patched, op.from_, op.to)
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
