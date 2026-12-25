"""Debt detectors: duplicate LLM calls, merge candidates, retries, hidden refs, dead nodes."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

import networkx as nx

from app.config import Settings
from app.graph import (
    compile_graph,
    hidden_references,
    is_llm_node,
    is_trigger_node,
)
from app.models.core import Finding, FindingType, TraceMetrics
from app.models.workflow import Trace

VOLATILE_PARAM_KEYS = {"position", "notes", "id", "name"}
_EXPR_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)
_WORD_RE = re.compile(r"[a-z]{4,}")


def node_fingerprint(node: dict) -> str:
    """Hash node type, stable parameters and resolved inputs (name/position ignored)."""
    params = {
        key: value
        for key, value in (node.get("parameters") or {}).items()
        if key not in VOLATILE_PARAM_KEYS
    }
    payload = json.dumps(
        {"type": node.get("type", ""), "params": params}, sort_keys=True, default=str
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _prompt_text(node: dict) -> str:
    params = node.get("parameters") or {}
    for key in ("text", "prompt", "systemPrompt", "message"):
        value = params.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _stable_prompt_tokens(node: dict) -> set[str]:
    text = _EXPR_RE.sub(" ", _prompt_text(node)).lower()
    return set(_WORD_RE.findall(text))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _node_outputs(name: str, traces: list[Trace]) -> list[dict | None]:
    outputs: list[dict | None] = []
    for trace in traces:
        for run in trace.node_runs:
            if run.node_name == name:
                outputs.append(run.output)
                break
    return outputs


def _identical_output_runs(names: list[str], traces: list[Trace]) -> tuple[int, int]:
    """Compare recorded outputs of the given nodes across executions with data."""
    identical = 0
    total = 0
    for trace in traces:
        by_name = {run.node_name: run.output for run in trace.node_runs}
        values = [by_name.get(name) for name in names]
        if any(value is None for value in values):
            continue
        total += 1
        first = json.dumps(values[0], sort_keys=True, default=str)
        if all(json.dumps(value, sort_keys=True, default=str) == first for value in values[1:]):
            identical += 1
    return identical, total


def _merge_groups(llm_nodes: list[dict], threshold: float) -> list[list[dict]]:
    """Cluster non-duplicate LLM nodes by prompt similarity, model and temperature."""
    clusters: list[list[dict]] = []
    token_sets = {node["name"]: _stable_prompt_tokens(node) for node in llm_nodes}
    used: set[str] = set()
    for index, node in enumerate(llm_nodes):
        if node["name"] in used:
            continue
        group = [node]
        used.add(node["name"])
        params = node.get("parameters") or {}
        for other in llm_nodes[index + 1 :]:
            if other["name"] in used:
                continue
            other_params = other.get("parameters") or {}
            same_model = params.get("model") == other_params.get("model")
            same_temp = params.get("temperature") == other_params.get("temperature")
            if not (same_model and same_temp):
                continue
            similarity = _jaccard(token_sets[node["name"]], token_sets[other["name"]])
            if similarity >= threshold:
                group.append(other)
                used.add(other["name"])
        if len(group) >= 3:
            clusters.append(group)
    return clusters


def detect_findings(
    workflow: dict,
    traces: list[Trace],
    metrics: TraceMetrics,
    settings: Settings,
) -> list[Finding]:
    """Run all detectors and return deterministic findings with evidence."""
    nodes = workflow.get("nodes", [])
    llm_nodes = [node for node in nodes if is_llm_node(node)]
    used_traces = [trace for trace in traces if trace.version_matches]
    findings: list[Finding] = []

    def add(**kwargs) -> None:
        findings.append(Finding(id=f"F{len(findings) + 1}", **kwargs))

    # 1. Duplicate LLM nodes (same fingerprint + identical recorded outputs)
    fingerprint_groups: dict[str, list[dict]] = defaultdict(list)
    for node in llm_nodes:
        fingerprint_groups[node_fingerprint(node)].append(node)
    duplicate_members: set[str] = set()
    for fingerprint, group in fingerprint_groups.items():
        if len(group) < 2:
            continue
        names = [node["name"] for node in group]
        identical, total = _identical_output_runs(names, used_traces)
        confidence = "high" if total > 0 and identical == total else "medium"
        duplicate_members.update(names)
        params = group[0].get("parameters") or {}
        evidence = {
            "identical_runs": identical,
            "total_runs": total,
            "executions_used": len(used_traces),
            "fingerprint": fingerprint[:12],
            "model": params.get("model"),
            "temperature": params.get("temperature"),
        }
        if total > 0:
            explanation = (
                f"{' and '.join(names)} have the same task fingerprint and produced identical "
                f"outputs in {identical}/{total} matching runs."
            )
        else:
            explanation = (
                f"{' and '.join(names)} have the same task fingerprint; no recorded outputs were "
                "available, so duplicate evidence is structural only (medium confidence)."
            )
        add(
            type=FindingType.DUPLICATE_LLM,
            severity="high" if confidence == "high" else "medium",
            confidence=confidence,
            nodes=names,
            evidence=evidence,
            explanation=explanation,
            what=f"LLM node repeated {len(names)} times with the same prompt and settings.",
            problem="The same work runs twice in every execution, adding cost and latency.",
            proposed_fix=f"Keep {names[0]}, remove {', '.join(names[1:])} and redirect consumers.",
            risk="Low: outputs matched in recorded runs; still verified by replay.",
            suggested_fix={
                "type": "DEDUPE",
                "keep": names[0],
                "remove": names[1:],
            },
        )

    # 2. Merge candidates (similar prompts, same model, different output schemas)
    remaining_llm = [node for node in llm_nodes if node["name"] not in duplicate_members]
    clusters = _merge_groups(remaining_llm, settings.prompt_similarity_threshold)
    for group in clusters:
        names = [node["name"] for node in group]
        tokens = [_stable_prompt_tokens(node) for node in group]
        similarity = min(
            _jaccard(tokens[i], tokens[j])
            for i in range(len(tokens))
            for j in range(i + 1, len(tokens))
        )
        params = group[0].get("parameters") or {}
        shared_refs = set.intersection(
            *[set(re.findall(r'\$node\["([^"]+)"\]', json.dumps(node.get("parameters", {})))) for node in group]
        ) if group else set()
        add(
            type=FindingType.MERGE_CANDIDATE,
            severity="medium",
            confidence="medium",
            nodes=names,
            evidence={
                "nodes": names,
                "prompt_similarity": round(similarity, 2),
                "shared_model": params.get("model"),
                "temperature": params.get("temperature"),
                "shared_input_refs": sorted(shared_refs),
                "note": "Structural hint only; merged behavior must be replayed.",
            },
            explanation=(
                f"{', '.join(names)} are similar evaluations of the same input and could be one "
                f"structured LLM call (prompt similarity {round(similarity, 2)})."
            ),
            what=f"{len(names)} related LLM evaluations of the same resume text.",
            problem="Related evaluations call the model separately, multiplying cost and latency.",
            proposed_fix="Consolidate into one structured call returning each score as a field; verify with replay.",
            risk="Medium: behavior change. Replay decides whether each field stays equivalent.",
            suggested_fix={"type": "CONSOLIDATE", "nodes": names, "new_name": "+".join(names)},
        )

    # 3. Retry-heavy nodes
    if metrics.retry_rate is not None and metrics.retry_rate >= settings.retry_heavy_threshold:
        retry_nodes = sorted(
            name for name, count in metrics.node_retry_counts.items() if count > 0
        )
        add(
            type=FindingType.RETRY_HEAVY,
            severity="high" if metrics.retry_rate >= 0.2 else "medium",
            confidence="high",
            nodes=retry_nodes,
            evidence={
                "retry_rate": round(metrics.retry_rate, 4),
                "runs_with_retry": metrics.runs_with_retry,
                "executions_fetched": metrics.executions_fetched,
                "threshold": settings.retry_heavy_threshold,
                "retries_by_node": {k: v for k, v in metrics.node_retry_counts.items() if v > 0},
            },
            explanation=(
                f"{round(metrics.retry_rate * 100, 1)}% of executions ({metrics.runs_with_retry}/"
                f"{metrics.executions_fetched}) hit at least one retry."
            ),
            what="Nodes that retry often during real executions.",
            problem="Retries add unpredictable latency and hide unstable steps.",
            proposed_fix="Review retry settings on the flagged nodes; no automatic change is proposed.",
            risk="Low: informational finding.",
            suggested_fix={"type": "REVIEW_ONLY", "nodes": retry_nodes},
        )

    # 4. Hidden dependencies (expression refs to non-adjacent nodes)
    graph = compile_graph(workflow)
    hidden = hidden_references(workflow)
    for node in nodes:
        name = node["name"]
        if name not in hidden:
            continue
        refs = hidden[name]
        predecessors = sorted(graph.predecessors(name)) if name in graph else []
        add(
            type=FindingType.HIDDEN_DEPENDENCY,
            severity="low",
            confidence="high",
            nodes=[name],
            evidence={
                "node": name,
                "references": refs,
                "adjacent_predecessors": predecessors,
            },
            explanation=(
                f"{name} reads data from {', '.join(refs)}, which is not a direct predecessor; "
                "the link is invisible in the graph."
            ),
            what="A node reads another node's data through an expression without a graph edge.",
            problem="Hidden links make failures hard to diagnose and break when nodes are renamed.",
            proposed_fix="Reference a direct upstream node, or add an explicit edge for the data flow.",
            risk="Low: expression rewrite is checked by the dangling-reference check.",
            suggested_fix={"type": "REWRITE_REFS", "node": name, "references": refs},
        )

    # 5. Dead nodes (flagged for review only, never auto-removed)
    triggers = [node["name"] for node in nodes if is_trigger_node(node)]
    stats_available = metrics.executions_used > 0
    for node in nodes:
        name = node["name"]
        if is_trigger_node(node):
            continue
        reachable = any(
            name in graph and trigger in graph and nx.has_path(graph, trigger, name)
            for trigger in triggers
        )
        executed = metrics.node_exec_counts.get(name, 0)
        never_executed = stats_available and executed == 0
        if not never_executed and reachable:
            continue
        if never_executed:
            explanation = (
                f"Never executed in {metrics.executions_used} runs: review. "
                "May be a rare error or fallback path."
            )
            confidence = "medium"
            executed_count = executed
        else:
            explanation = "No incoming path from any trigger: statically unreachable (high confidence). Review."
            confidence = "high"
            executed_count = executed
        add(
            type=FindingType.DEAD_NODE,
            severity="low",
            confidence=confidence,
            nodes=[name],
            evidence={
                "node": name,
                "runs_executed": executed_count,
                "runs_sampled": metrics.executions_used,
                "statically_reachable": reachable,
            },
            explanation=explanation,
            what="A node that never ran in the sampled history or cannot be reached.",
            problem="Unused steps add confusion and may hide stale logic.",
            proposed_fix="Flagged for review only; not removed automatically.",
            risk="Low: may be a rare fallback path.",
            suggested_fix={"type": "REVIEW_ONLY", "nodes": [name]},
        )

    return findings
