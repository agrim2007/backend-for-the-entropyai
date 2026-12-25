"""Analysis orchestrator: graph payload, findings, score for one workflow."""

from __future__ import annotations

from app.analyzer.detectors import detect_findings
from app.analyzer.metrics import compute_metrics
from app.config import Settings
from app.graph import compile_graph, hidden_references, is_llm_node, node_category
from app.models.core import Finding, GraphEdge, GraphNode, ScoreBreakdown, TraceMetrics
from app.models.workflow import Trace
from app.score import compute_score


def graph_payload(workflow: dict, findings: list[Finding]) -> tuple[list[GraphNode], list[GraphEdge]]:
    """Build UI-ready graph nodes (with debt colors) and edges from the workflow."""
    severity_rank = {"high": 3, "medium": 2, "low": 1}
    node_findings: dict[str, list[Finding]] = {}
    for finding in findings:
        for name in finding.nodes:
            node_findings.setdefault(name, []).append(finding)

    graph_nodes: list[GraphNode] = []
    for node in workflow.get("nodes", []):
        name = node["name"]
        related = node_findings.get(name, [])
        if related:
            worst = max(related, key=lambda f: severity_rank.get(f.severity, 0))
            debt = "red" if worst.severity == "high" else "yellow" if worst.severity == "medium" else "green"
        else:
            debt = "green"
        graph_nodes.append(
            GraphNode(
                id=node.get("id", name),
                name=name,
                type=node.get("type", ""),
                category=node_category(node),
                parameters=node.get("parameters", {}),
                debt=debt,
                findings=[f.id for f in related],
            )
        )

    edges: list[GraphEdge] = []
    for source, outputs in (workflow.get("connections") or {}).items():
        seen: set[str] = set()
        for branches in (outputs or {}).values():
            if not isinstance(branches, list):
                continue
            for branch in branches or []:
                for edge in branch or []:
                    target = edge.get("node") if isinstance(edge, dict) else None
                    if target and (source, target) not in seen:
                        seen.add((source, target))
                        edges.append(GraphEdge(source=source, target=target))
    return graph_nodes, edges


def analyze_workflow(
    workflow_redacted: dict,
    traces: list[Trace],
    settings: Settings,
    target_cost: float | None = None,
    target_latency: float | None = None,
) -> tuple[list[Finding], ScoreBreakdown, TraceMetrics]:
    """Analyze a redacted workflow with traces and return findings, score and metrics."""
    metrics = compute_metrics(traces, workflow_redacted, settings.price_per_llm_call_inr)
    findings = detect_findings(workflow_redacted, traces, metrics, settings)
    graph = compile_graph(workflow_redacted)
    llm_count = sum(1 for node in workflow_redacted.get("nodes", []) if is_llm_node(node))
    hidden_count = len(hidden_references(workflow_redacted))
    cost_target = settings.target_cost_inr if target_cost is None else target_cost
    latency_target = settings.target_latency_s if target_latency is None else target_latency
    score = compute_score(
        findings=findings,
        total_llm_nodes=llm_count,
        hidden_node_count=hidden_count,
        total_nodes=graph.number_of_nodes(),
        metrics=metrics,
        settings=settings,
        target_cost=cost_target,
        target_latency=latency_target,
    )
    return findings, score, metrics
