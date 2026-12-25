"""Structural safety checks run on candidate workflows (used by the validator suite)."""

from __future__ import annotations

from app.graph import cycle_nodes, side_effect_nodes
from app.patches.generator import aggregation_context


def safety_violations(base_workflow: dict, candidate_workflow: dict) -> list[str]:
    """Return a list of safety-rule violations found in a candidate workflow."""
    violations: list[str] = []
    base_nodes = {node["name"]: node for node in base_workflow.get("nodes", [])}
    cand_nodes = {node["name"]: node for node in candidate_workflow.get("nodes", [])}
    base_effects = set(side_effect_nodes(base_workflow))
    cand_effects = set(side_effect_nodes(candidate_workflow))

    for name in sorted(base_effects - cand_effects):
        violations.append(f"side_effect_node_removed: '{name}'")
    for name in sorted(cand_effects - base_effects):
        violations.append(f"unauthorized_side_effect_node_added: '{name}'")

    base_ctx = aggregation_context(base_workflow)
    cand_ctx = aggregation_context(candidate_workflow)
    if base_ctx.get("schema_validation", True) and not cand_ctx.get("schema_validation", True):
        violations.append("schema_validation_removed")

    for name, node in base_nodes.items():
        if node.get("retryOnFail") and name in cand_nodes and not cand_nodes[name].get("retryOnFail"):
            violations.append(f"retry_removed: '{name}'")

    if isinstance(base_ctx.get("scoring"), dict) and isinstance(cand_ctx.get("scoring"), dict):
        if base_ctx["scoring"].get("weights") != cand_ctx["scoring"].get("weights"):
            violations.append("scoring_weights_changed")
        if base_ctx["scoring"].get("shortlist_threshold") != cand_ctx["scoring"].get(
            "shortlist_threshold"
        ):
            violations.append("decision_threshold_changed")

    new_cycles = set(cycle_nodes(candidate_workflow)) - set(cycle_nodes(base_workflow))
    if new_cycles:
        violations.append(f"workflow_has_new_cycle: {sorted(new_cycles)}")
    return violations
