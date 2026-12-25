"""Estimated post-patch metrics and Debt Score (formula-based, not replayed)."""

from __future__ import annotations

from app.analyzer.detectors import detect_findings
from app.config import Settings
from app.graph import compile_graph, hidden_references, is_llm_node, node_names
from app.models.core import Finding, ScoreBreakdown, TraceMetrics
from app.models.patch import Patch
from app.patches.ops import apply_patch_ops, validate_patched_workflow
from app.score import compute_score


def _node_duration(node: dict, metrics: TraceMetrics) -> float:
    params = node.get("parameters") or {}
    merged_from = params.get("merged_from")
    if isinstance(merged_from, list) and merged_from:
        return max(
            float(metrics.node_median_duration_s.get(name, 0.0)) for name in merged_from
        )
    return float(metrics.node_median_duration_s.get(node["name"], 0.0))


def patched_metrics(
    patched: dict, metrics: TraceMetrics, price_per_call: float
) -> tuple[TraceMetrics, int, int]:
    """Estimate post-patch cost/latency from per-node median durations; returns metrics and LLM counts."""
    llm_before = metrics.metrics_llm_calls if hasattr(metrics, "metrics_llm_calls") else 0
    llm_after = sum(1 for node in patched.get("nodes", []) if is_llm_node(node))
    duration_by_node: dict[str, float] = {}
    exec_counts: dict[str, int] = {}
    retries: dict[str, int] = {}
    latency_after = 0.0
    executed = metrics.executions_used
    for node in patched.get("nodes", []):
        duration = _node_duration(node, metrics)
        duration_by_node[node["name"]] = duration
        latency_after += duration
        merged_from = (node.get("parameters") or {}).get("merged_from")
        if isinstance(merged_from, list) and merged_from:
            exec_counts[node["name"]] = executed
            retries[node["name"]] = sum(metrics.node_retry_counts.get(m, 0) for m in merged_from)
        else:
            name = node["name"]
            exec_counts[name] = metrics.node_exec_counts.get(name, executed)
            retries[name] = metrics.node_retry_counts.get(name, 0)
    cost_after = llm_after * price_per_call
    post = TraceMetrics(
        executions_fetched=metrics.executions_fetched,
        executions_used=metrics.executions_used,
        executions_ignored=metrics.executions_ignored,
        runs_with_retry=metrics.runs_with_retry,
        total_retries=metrics.total_retries,
        retry_rate=metrics.retry_rate,
        median_cost_inr=cost_after,
        median_latency_s=round(latency_after, 4),
        node_median_duration_s=duration_by_node,
        node_retry_counts={k: v for k, v in retries.items() if v > 0},
        node_exec_counts=exec_counts,
    )
    return post, llm_before, llm_after


def estimate_after(
    workflow: dict,
    ops: list,
    analysis_findings: list[Finding],
    metrics: TraceMetrics,
    settings: Settings,
    target_cost: float | None = None,
    target_latency: float | None = None,
) -> tuple[dict, ScoreBreakdown, int, int, float, float]:
    """Apply ops to a copy, estimate post-patch findings/score/cost and return them."""
    patched = apply_patch_ops(workflow, ops)
    validate_patched_workflow(patched)
    post_metrics, _, _ = patched_metrics(patched, metrics, settings.price_per_llm_call_inr)
    post_findings = detect_findings(patched, [], post_metrics, settings)
    graph = compile_graph(patched)
    llm_before = sum(1 for node in workflow.get("nodes", []) if is_llm_node(node))
    llm_after = sum(1 for node in patched.get("nodes", []) if is_llm_node(node))
    hidden_after = len(hidden_references(patched))
    cost_target = settings.target_cost_inr if target_cost is None else target_cost
    latency_target = settings.target_latency_s if target_latency is None else target_latency
    score_after = compute_score(
        findings=post_findings,
        total_llm_nodes=llm_after,
        hidden_node_count=hidden_after,
        total_nodes=graph.number_of_nodes(),
        metrics=post_metrics,
        settings=settings,
        target_cost=cost_target,
        target_latency=latency_target,
    )
    cost_before = metrics.median_cost_inr or 0.0
    cost_after = post_metrics.median_cost_inr or 0.0
    return patched, score_after, llm_before, llm_after, float(cost_before), float(cost_after)


def estimate_patch(workflow: dict, patch: Patch, findings: list[Finding], metrics: TraceMetrics, settings: Settings) -> dict:
    """Convenience wrapper returning the estimated score and cost for one patch."""
    patched, score_after, llm_before, llm_after, cost_before, cost_after = estimate_after(
        workflow, patch.ops, findings, metrics, settings
    )
    return {
        "patched": patched,
        "score_after": score_after,
        "llm_calls_before": llm_before,
        "llm_calls_after": llm_after,
        "cost_per_run_before": cost_before,
        "cost_per_run_after": cost_after,
        "node_count_after": len(node_names(patched)),
    }
