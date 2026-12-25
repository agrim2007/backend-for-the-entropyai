"""Debt Score: weighted heuristic factors with renormalization when targets are unset."""

from __future__ import annotations

from typing import Literal

from app.config import Settings
from app.models.core import Finding, FindingType, ScoreBreakdown, TraceMetrics

WEIGHTS: dict[str, float] = {"R": 0.30, "F": 0.25, "C": 0.20, "L": 0.15, "M": 0.10}


def band_for(score: float) -> Literal["green", "yellow", "red"]:
    """Map a Debt Score to its band: 0-30 green, 31-60 yellow, 61-100 red."""
    if score <= 30:
        return "green"
    if score <= 60:
        return "yellow"
    return "red"


score_band = band_for


def debt_score(factors: dict[str, float | None]) -> float:
    """Compute the Debt Score (0-100, rounded) excluding None factors and renormalizing weights."""
    active = {key: value for key, value in factors.items() if value is not None}
    if not active:
        return 0.0
    total_weight = sum(WEIGHTS[key] for key in active)
    if total_weight <= 0:
        return 0.0
    value = 100 * sum(WEIGHTS[key] * float(v) for key, v in active.items()) / total_weight
    return float(round(value))


def compute_factors(
    findings: list[Finding],
    total_llm_nodes: int,
    hidden_node_count: int,
    total_nodes: int,
    metrics: TraceMetrics,
    target_cost: float | None,
    target_latency: float | None,
    price_per_call: float = 1.0,
) -> dict[str, float | None]:
    """Compute the five raw factors R, F, C, L, M from findings and measured trace metrics."""
    redundant_groups = [
        finding
        for finding in findings
        if finding.type in (FindingType.DUPLICATE_LLM, FindingType.MERGE_CANDIDATE)
    ]
    excess_calls = sum(max(len(set(f.nodes)) - 1, 0) for f in redundant_groups)
    if total_llm_nodes > 0:
        r_factor: float | None = min(excess_calls / total_llm_nodes, 1.0)
    else:
        r_factor = 0.0

    f_factor: float | None = None
    if metrics.retry_rate is not None:
        f_factor = min(metrics.retry_rate / 0.20, 1.0)

    c_factor: float | None = None
    if target_cost is not None and metrics.median_cost_inr is not None and metrics.median_cost_inr > 0:
        c_factor = max(0.0, 1.0 - target_cost / metrics.median_cost_inr)

    l_factor: float | None = None
    if (
        target_latency is not None
        and metrics.median_latency_s is not None
        and metrics.median_latency_s > 0
    ):
        l_factor = max(0.0, 1.0 - target_latency / metrics.median_latency_s)

    m_factor: float | None = (hidden_node_count / total_nodes) if total_nodes > 0 else 0.0

    return {"R": r_factor, "F": f_factor, "C": c_factor, "L": l_factor, "M": m_factor}


def compute_score(
    findings: list[Finding],
    total_llm_nodes: int,
    hidden_node_count: int,
    total_nodes: int,
    metrics: TraceMetrics,
    settings: Settings,
    target_cost: float | None,
    target_latency: float | None,
) -> ScoreBreakdown:
    """Build the complete ScoreBreakdown including band and measured metrics."""
    factors = compute_factors(
        findings=findings,
        total_llm_nodes=total_llm_nodes,
        hidden_node_count=hidden_node_count,
        total_nodes=total_nodes,
        metrics=metrics,
        target_cost=target_cost,
        target_latency=target_latency,
        price_per_call=settings.price_per_llm_call_inr,
    )
    score = debt_score(factors)
    return ScoreBreakdown(
        R=factors["R"],
        F=factors["F"],
        C=factors["C"],
        L=factors["L"],
        M=factors["M"],
        score=score,
        band=band_for(score),
        metrics={
            "llm_calls": total_llm_nodes,
            "hidden_nodes": hidden_node_count,
            "total_nodes": total_nodes,
            "retry_rate": metrics.retry_rate,
            "cost_inr": metrics.median_cost_inr,
            "latency_s": metrics.median_latency_s,
            "target_cost_inr": target_cost,
            "target_latency_s": target_latency,
        },
    )
