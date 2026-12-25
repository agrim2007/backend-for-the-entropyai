"""Graph compiler: n8n workflow JSON to NetworkX DAG, scope check, expression refs."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import networkx as nx

LLM_TYPE_HINTS = ("langchain", "lmchat", "llm", "openai", "anthropic", "gemini", "ollama")
SIDE_EFFECT_TYPE_HINTS = (
    "postgres",
    "mysql",
    "mongo",
    "supabase",
    "airtable",
    "googlesheets",
    "emailsend",
    "email",
    "gmail",
    "smtp",
    "slack",
    "telegram",
    "discord",
    "httprequest",
    "webhook",
)

_NODE_REF_PATTERNS = (
    re.compile(r'\$node\["([^"]+)"\]'),
    re.compile(r"\$node\['([^']+)'\]"),
)


def compile_graph(workflow: dict) -> nx.DiGraph:
    """Compile an n8n workflow into a directed graph of node names with metadata."""
    graph = nx.DiGraph()
    for node in workflow.get("nodes", []):
        graph.add_node(
            node["name"],
            id=node.get("id", node["name"]),
            type=node.get("type", ""),
            params=node.get("parameters", {}),
            node=node,
        )
    for source, outputs in (workflow.get("connections") or {}).items():
        if source not in graph:
            continue
        for branches in (outputs or {}).values():
            if not isinstance(branches, list):
                continue
            for branch in branches or []:
                for edge in branch or []:
                    target = edge.get("node") if isinstance(edge, dict) else None
                    if target and target in graph:
                        graph.add_edge(source, target)
    return graph


def check_scope(graph: nx.DiGraph) -> str:
    """Return "OK" for a DAG, otherwise "OUT_OF_SCOPE" (loops are unsupported)."""
    return "OK" if nx.is_directed_acyclic_graph(graph) else "OUT_OF_SCOPE"


def cycle_nodes(workflow: dict) -> list[str]:
    """Return node names that sit inside a cycle (loops are flagged, not blocking)."""
    graph = compile_graph(workflow)
    nodes: list[str] = []
    for component in nx.strongly_connected_components(graph):
        if len(component) > 1:
            nodes.extend(sorted(component))
        elif len(component) == 1:
            only = next(iter(component))
            if graph.has_edge(only, only):
                nodes.append(only)
    return sorted(set(nodes))


def node_names(workflow: dict) -> list[str]:
    """Return node names in workflow order."""
    return [node["name"] for node in workflow.get("nodes", [])]


def topological_order(workflow: dict) -> list[str]:
    """Return node names in topological order (raises if cyclic)."""
    graph = compile_graph(workflow)
    return list(nx.topological_sort(graph))


def is_llm_node(node: dict) -> bool:
    """Return True when the node represents an LLM call."""
    lowered = str(node.get("type", "")).lower()
    return any(hint in lowered for hint in LLM_TYPE_HINTS)


def is_trigger_node(node: dict) -> bool:
    """Return True when the node starts a workflow run."""
    lowered = str(node.get("type", "")).lower()
    if "respondtowebhook" in lowered:
        return False
    return "trigger" in lowered or lowered.endswith("webhook")


def is_side_effect_node(node: dict) -> bool:
    """Return True when the node changes external state or performs network calls."""
    if is_trigger_node(node):
        return False
    lowered = str(node.get("type", "")).lower()
    if any(hint in lowered for hint in SIDE_EFFECT_TYPE_HINTS):
        return True
    method = str((node.get("parameters") or {}).get("method", "")).upper()
    return method in {"POST", "PUT", "PATCH", "DELETE"}


def node_category(node: dict) -> str:
    """Classify a node as trigger, llm, side_effect or logic."""
    if is_trigger_node(node):
        return "trigger"
    if is_llm_node(node):
        return "llm"
    if is_side_effect_node(node):
        return "side_effect"
    return "logic"


def iter_node_strings(value: Any) -> Iterator[str]:
    """Yield every string nested inside a parameters structure."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_node_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_node_strings(item)


def all_strings(workflow: dict) -> list[tuple[str, str]]:
    """Return (node_name, string) pairs for every string in every node's parameters."""
    pairs: list[tuple[str, str]] = []
    for node in workflow.get("nodes", []):
        for text in iter_node_strings(node.get("parameters", {})):
            if "{{" in text or "$node[" in text:
                pairs.append((node["name"], text))
    return pairs


def extract_expression_refs(text: str) -> list[str]:
    """Extract referenced node names from n8n $node["..."] expressions in text."""
    refs: list[str] = []
    for pattern in _NODE_REF_PATTERNS:
        for match in pattern.findall(text):
            if match not in refs:
                refs.append(match)
    return refs


def referenced_nodes(workflow: dict) -> dict[str, list[str]]:
    """Map each node name to the nodes it references through expressions."""
    result: dict[str, list[str]] = {}
    for node in workflow.get("nodes", []):
        refs: list[str] = []
        for text in iter_node_strings(node.get("parameters", {})):
            if "{{" not in text and "$node[" not in text:
                continue
            for ref in extract_expression_refs(text):
                if ref not in refs:
                    refs.append(ref)
        result[node["name"]] = refs
    return result


def hidden_references(workflow: dict) -> dict[str, list[str]]:
    """Map nodes to expression references that are not direct predecessors."""
    graph = compile_graph(workflow)
    refs_map = referenced_nodes(workflow)
    hidden: dict[str, list[str]] = {}
    for name, refs in refs_map.items():
        if name not in graph:
            continue
        predecessors = set(graph.predecessors(name))
        hidden_refs = [ref for ref in refs if ref in graph and ref != name and ref not in predecessors]
        if hidden_refs:
            hidden[name] = hidden_refs
    return hidden


def dangling_references(workflow: dict) -> list[dict]:
    """Return every expression reference that points to a node that does not exist."""
    names = set(node_names(workflow))
    dangling: list[dict] = []
    for node_name, text in all_strings(workflow):
        for ref in extract_expression_refs(text):
            if ref not in names:
                dangling.append({"node": node_name, "reference": ref, "expression": text})
    return dangling


def find_dangling(workflow: dict) -> list[tuple[str, str]]:
    """Return (expression, missing_node) pairs; an empty list means no dangling refs."""
    return [(item["expression"], item["reference"]) for item in dangling_references(workflow)]


def rewrite_refs_in_text(text: str, old: str, new: str) -> str:
    """Rewrite every $node["old"] / $node['old'] reference to the new node name."""
    text = text.replace(f'$node["{old}"]', f'$node["{new}"]')
    text = text.replace(f"$node['{old}']", f'$node["{new}"]')
    return text


def side_effect_nodes(workflow: dict) -> list[str]:
    """Return names of side-effect nodes (DB writes, email, HTTP mutations)."""
    return [node["name"] for node in workflow.get("nodes", []) if is_side_effect_node(node)]


def version_marker(workflow: dict) -> str:
    """Return the workflow version marker (versionId or updatedAt)."""
    marker = workflow.get("versionId") or workflow.get("updatedAt")
    return str(marker) if marker is not None else ""


def successors_after(workflow: dict, node_name: str) -> list[str]:
    """Return direct successors of a node in the workflow graph."""
    graph = compile_graph(workflow)
    if node_name not in graph:
        return []
    return list(graph.successors(node_name))
