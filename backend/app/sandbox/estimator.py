"""What-If Sandbox: instant formula-based estimate on a graph copy (never sufficient to approve)."""

from __future__ import annotations

import copy

from app.analyzer.detectors import detect_findings
from app.config import Settings
from app.errors import PatchApplyError, ValidationError
from app.graph import compile_graph, hidden_references, is_llm_node, is_side_effect_node
from app.models.core import Finding, ScoreBreakdown, TraceMetrics
from app.models.patch import PatchOp
from app.models.pr import SandboxEstimate
from app.patches.estimator import patched_metrics
from app.patches.ops import apply_patch_ops
from app.score import compute_score


def _build_ops(workflow: dict, action: str, target_nodes: list[str]) -> list[PatchOp]:
    names = {node["name"] for node in workflow.get("nodes", [])}
    missing = [name for name in target_nodes if name not in names]
    if missing:
        raise ValidationError(f"Unknown target node(s): {missing}")
    if action == "remove_node":
        if len(target_nodes) != 1:
            raise ValidationError("remove_node expects exactly one target node")
        return [PatchOp(op="remove_node", node=target_nodes[0])]
    if action == "merge_nodes":
        if len(target_nodes) < 2:
            raise ValidationError("merge_nodes expects at least two target nodes")
        new_name = "+".join(target_nodes)
        ops = [PatchOp(op="merge_llm_nodes", nodes=target_nodes, new_name=new_name)]
        for name in target_nodes:
            ops.append(PatchOp(op="rewrite_refs", **{"from": name, "to": new_name}))
        return ops
    raise ValidationError(f"Unknown sandbox action '{action}'")


def _warnings(workflow: dict, action: str, target_nodes: list[str]) -> list[str]:
    warnings: list[str] = []
    nodes_by_name = {node["name"]: node for node in workflow.get("nodes", [])}
    removed = set(target_nodes) if action == "remove_node" else set()
    for node in workflow.get("nodes", []):
        if node["name"] in removed:
            continue
        text = str(node.get("parameters", ""))
        for target in target_nodes:
            if target in text and f'$node["{target}"]' in text:
                warnings.append(
                    f"{node['name']} node references {target}; expression rewrite required."
                )
    for target in target_nodes:
        node = nodes_by_name.get(target)
        if node is None:
            continue
        if is_side_effect_node(node):
            warnings.append(
                f"{target} performs a side effect (email/database/HTTP); patches do not touch side-effect nodes."
            )
        consumers = [
            source
            for source, outputs in (workflow.get("connections") or {}).items()
            for branch in (outputs or {}).get("main", []) or []
            for edge in branch or []
            if edge.get("node") == target
        ]
        if action == "remove_node" and consumers:
            warnings.append(
                f"Removing {target} drops its incoming links from: {', '.join(sorted(set(consumers)))}."
            )
    if action == "merge_nodes":
        for target in target_nodes:
            node = nodes_by_name.get(target)
            if node is not None and not is_llm_node(node):
                warnings.append(f"{target} is not an LLM node; merging may change behavior.")
    return warnings


def estimate_what_if(
    workflow: dict,
    findings: list[Finding],
    metrics: TraceMetrics,
    settings: Settings,
    action: str,
    target_nodes: list[str],
    target_cost: float | None = None,
    target_latency: float | None = None,
) -> SandboxEstimate:
    """Estimate LLM calls, Debt Score and cost after a hypothetical change."""
    ops = _build_ops(workflow, action, target_nodes)
    warnings = _warnings(workflow, action, target_nodes)
    try:
        patched = apply_patch_ops(copy.deepcopy(workflow), ops)
    except PatchApplyError as exc:
        raise ValidationError(exc.message) from exc

    post_metrics, _, _ = patched_metrics(patched, metrics, settings.price_per_llm_call_inr)
    post_findings = detect_findings(patched, [], post_metrics, settings)
    graph_before = compile_graph(workflow)
    graph_after = compile_graph(patched)
    llm_before = sum(1 for node in workflow.get("nodes", []) if is_llm_node(node))
    llm_after = sum(1 for node in patched.get("nodes", []) if is_llm_node(node))
    cost_target = settings.target_cost_inr if target_cost is None else target_cost
    latency_target = settings.target_latency_s if target_latency is None else target_latency

    score_before = compute_score(
        findings=findings,
        total_llm_nodes=llm_before,
        hidden_node_count=len(hidden_references(workflow)),
        total_nodes=graph_before.number_of_nodes(),
        metrics=metrics,
        settings=settings,
        target_cost=cost_target,
        target_latency=latency_target,
    )
    score_after: ScoreBreakdown = compute_score(
        findings=post_findings,
        total_llm_nodes=llm_after,
        hidden_node_count=len(hidden_references(patched)),
        total_nodes=graph_after.number_of_nodes(),
        metrics=post_metrics,
        settings=settings,
        target_cost=cost_target,
        target_latency=latency_target,
    )

    cost_before = float(metrics.median_cost_inr or 0.0)
    cost_after = float(post_metrics.median_cost_inr or 0.0)
    monthly = settings.monthly_runs_assumption
    return SandboxEstimate(
        action=action,
        target_nodes=target_nodes,
        llm_calls_before=llm_before,
        llm_calls_after=llm_after,
        score_before=score_before.score,
        score_after=score_after.score,
        band_before=score_before.band,
        band_after=score_after.band,
        cost_per_run_before=cost_before,
        cost_per_run_after=cost_after,
        cost_per_month_before=round(cost_before * monthly, 2),
        cost_per_month_after=round(cost_after * monthly, 2),
        warnings=warnings,
    )
