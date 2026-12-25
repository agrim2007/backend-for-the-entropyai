"""Trace metrics: retry rate, median cost/latency, per-node durations and outputs."""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from app.graph import is_llm_node
from app.models.core import TraceMetrics
from app.models.workflow import Trace


def _median_or_none(values: list[float]) -> float | None:
    return float(median(values)) if values else None


def node_output_map(trace: Trace) -> dict[str, dict | None]:
    """Map node names to their recorded output for one execution."""
    return {run.node_name: run.output for run in trace.node_runs}


def compute_metrics(traces: list[Trace], workflow: dict, price_per_call: float = 1.0) -> TraceMetrics:
    """Compute runtime metrics from traces; units: cost INR, latency seconds."""
    fetched = len(traces)
    used = [trace for trace in traces if trace.version_matches]
    ignored = fetched - len(used)
    llm_names = {node["name"] for node in workflow.get("nodes", []) if is_llm_node(node)}

    runs_with_retry = sum(
        1 for trace in used if any(run.retries > 0 for run in trace.node_runs)
    )
    total_retries = sum(run.retries for trace in used for run in trace.node_runs)
    retry_rate = (runs_with_retry / fetched) if fetched else None

    costs: list[float] = []
    latencies: list[float] = []
    node_durations: dict[str, list[float]] = defaultdict(list)
    node_retries: dict[str, int] = defaultdict(int)
    node_execs: dict[str, int] = defaultdict(int)

    for trace in used:
        llm_runs = sum(1 for run in trace.node_runs if run.node_name in llm_names)
        cost = trace.cost_inr if trace.cost_inr is not None else llm_runs * price_per_call
        costs.append(float(cost))
        latencies.append(trace.duration_ms / 1000.0)
        for run in trace.node_runs:
            node_durations[run.node_name].append(run.duration_ms / 1000.0)
            node_retries[run.node_name] += run.retries
            node_execs[run.node_name] += 1

    return TraceMetrics(
        executions_fetched=fetched,
        executions_used=len(used),
        executions_ignored=ignored,
        runs_with_retry=runs_with_retry,
        total_retries=total_retries,
        retry_rate=retry_rate,
        median_cost_inr=_median_or_none(costs),
        median_latency_s=_median_or_none(latencies),
        node_median_duration_s={name: float(median(vals)) for name, vals in node_durations.items()},
        node_retry_counts=dict(node_retries),
        node_exec_counts=dict(node_execs),
    )
