"""Generic replay support for any acyclic n8n workflow (auto fixtures, mock/live simulation)."""

from __future__ import annotations

import copy
import hashlib
from typing import Any

from app.graph import (
    compile_graph,
    is_llm_node,
    is_side_effect_node,
    is_trigger_node,
    node_names,
)
from app.models.replay import Fixture, FixtureResult
from app.models.workflow import Trace
from app.replay.simulator import PROMPT_CHANGE_SHIFT, SimulationResult
from app.replay.stubs import canonical_effects, stub_side_effects


def is_structured_fixture(fixture: Fixture) -> bool:
    """Return True for the scripted scoring-contract fixtures (skills/experience/fit demo)."""
    return (
        "final_score" in fixture.old_output
        and "decision" in fixture.old_output
        and "Skills" in fixture.node_outputs
    )


def sink_nodes(workflow: dict) -> list[str]:
    """Return node names with no outgoing edges."""
    graph = compile_graph(workflow)
    return [name for name in node_names(workflow) if graph.out_degree(name) == 0]


def reachable_workflow(workflow: dict) -> dict:
    """Return a copy containing only nodes reachable from a trigger (dead branches dropped)."""
    graph = compile_graph(workflow)
    reachable: set[str] = set()
    for node in workflow.get("nodes", []):
        if not is_trigger_node(node):
            continue
        reachable.add(node["name"])
        stack = [node["name"]]
        while stack:
            current = stack.pop()
            if current not in graph:
                continue
            for nxt in graph.successors(current):
                if nxt not in reachable:
                    reachable.add(nxt)
                    stack.append(nxt)
    kept = [node for node in workflow.get("nodes", []) if node["name"] in reachable]
    kept_names = {node["name"] for node in kept}
    connections: dict = {}
    for source, outputs in (workflow.get("connections") or {}).items():
        if source not in kept_names:
            continue
        new_outputs: dict = {}
        for conn_type, branches in (outputs or {}).items():
            if not isinstance(branches, list):
                new_outputs[conn_type] = branches
                continue
            new_outputs[conn_type] = [
                [
                    edge
                    for edge in branch
                    if isinstance(edge, dict) and edge.get("node") in kept_names
                ]
                if isinstance(branch, list)
                else branch
                for branch in branches
            ]
        connections[source] = new_outputs
    return {**workflow, "nodes": kept, "connections": connections}


def _retry_enabled(node: dict) -> bool:
    params = node.get("parameters") or {}
    return bool(node.get("retryOnFail") or params.get("retryOnFail"))


def generate_auto_fixtures(
    workflow: dict, traces: list[Trace], trace_source: str = "synthetic"
) -> tuple[list[Fixture], list[Fixture]]:
    """Derive repair and held-out fixtures from a workflow's recorded executions."""
    used = [trace for trace in traces if trace.version_matches and trace.has_node_outputs]
    effective = reachable_workflow(workflow)
    sinks = sink_nodes(effective)
    effects = stub_side_effects(effective)
    source = "synthetic" if "synthetic" in trace_source else "real"
    fixtures: list[Fixture] = []
    for trace in used:
        node_outputs = {
            run.node_name: copy.deepcopy(run.output)
            for run in trace.node_runs
            if isinstance(run.output, dict)
        }
        if not node_outputs:
            continue
        if sinks:
            old_output = {sink: node_outputs.get(sink, {}) for sink in sinks}
        else:
            last = trace.node_runs[-1].node_name if trace.node_runs else ""
            old_output = {"output": node_outputs.get(last, {})}
        meta: dict[str, Any] = {}
        retry_nodes = [run.node_name for run in trace.node_runs if run.retries > 0]
        if retry_nodes:
            meta["transient_error_node"] = retry_nodes[0]
        fixtures.append(
            Fixture(
                id=f"auto_{trace.execution_id}",
                split="repair",
                source=source,
                input=dict(trace.trigger_input),
                old_output=old_output,
                old_side_effects=effects,
                node_outputs=node_outputs,
                meta=meta,
                label="auto-generated from executions",
            )
        )
    ordered = sorted(fixtures, key=lambda item: hashlib.sha256(item.id.encode()).hexdigest())
    if len(ordered) < 2:
        return ordered, []
    repair_count = max(1, (len(ordered) * 2) // 3)
    repair = ordered[:repair_count]
    heldout = ordered[repair_count:]
    repair = [fixture.model_copy(update={"split": "repair"}) for fixture in repair]
    heldout = [fixture.model_copy(update={"split": "heldout"}) for fixture in heldout]
    return repair, heldout


def _recorded_output(node: dict, fixture: Fixture) -> dict | None:
    value = fixture.node_outputs.get(node["name"])
    return value if isinstance(value, dict) else None


def _shift_numeric_scores(recorded: dict) -> dict:
    shifted = copy.deepcopy(recorded)
    for key, value in shifted.items():
        if "score" in key.lower() and isinstance(value, (int, float)) and not isinstance(value, bool):
            shifted[key] = value + PROMPT_CHANGE_SHIFT
    return shifted


def _corrupt_mixed(recorded: dict) -> dict:
    corrupted = copy.deepcopy(recorded)
    for key, value in corrupted.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            corrupted[key] = "invalid"
    return corrupted


def simulate_generic(
    base_workflow: dict,
    candidate_workflow: dict,
    fixture: Fixture,
    live_merged_outputs: dict[str, dict] | None = None,
) -> SimulationResult:
    """Simulate a candidate workflow on a generic fixture using recorded node outputs."""
    result = SimulationResult()
    base_nodes = {node["name"]: node for node in base_workflow.get("nodes", [])}
    candidate_nodes = {node["name"]: node for node in candidate_workflow.get("nodes", [])}
    transient = fixture.meta.get("transient_error_node")
    order = node_names(candidate_workflow)

    outputs: dict[str, dict] = {}
    merged_outputs: dict[str, dict] = {}
    for name in order:
        node = candidate_nodes[name]
        params = node.get("parameters") or {}
        if transient == name and not _retry_enabled(node):
            result.errors.append(f"transient error on '{name}' was not retried (retry disabled)")
        merged_from = params.get("merged_from")
        if is_llm_node(node) and isinstance(merged_from, list) and merged_from:
            per_member: dict[str, dict] = {}
            for member in merged_from:
                recorded = fixture.node_outputs.get(member)
                per_member[member] = copy.deepcopy(recorded) if isinstance(recorded, dict) else {}
            live = (live_merged_outputs or {}).get(name)
            if isinstance(live, dict):
                for member in merged_from:
                    sub = live.get(member)
                    per_member[member] = sub if isinstance(sub, dict) else copy.deepcopy(live)
            keysets = {tuple(sorted(value)) for value in per_member.values() if isinstance(value, dict)}
            if len(keysets) > 1:
                per_member = {member: _corrupt_mixed(value) for member, value in per_member.items()}
            merged_outputs[name] = per_member
            outputs[name] = {key: value for key, value in per_member.items()}
            continue
        recorded = _recorded_output(node, fixture)
        if recorded is None:
            if is_side_effect_node(node):
                outputs[name] = {}
                continue
            result.errors.append(f"missing recorded output for node '{name}'")
            outputs[name] = {}
            continue
        if name in base_nodes:
            base_params = base_nodes[name].get("parameters") or {}
            if (
                base_params.get("text") != params.get("text")
                or base_params.get("model") != params.get("model")
                or base_params.get("temperature") != params.get("temperature")
            ):
                recorded = _shift_numeric_scores(recorded)
        outputs[name] = recorded
        if is_llm_node(node):
            merged_outputs[name] = {name: recorded}

    sinks = sink_nodes(candidate_workflow)
    result.output = {sink: outputs.get(sink, {}) for sink in sinks}
    result.per_node_outputs = merged_outputs
    result.side_effects = stub_side_effects(candidate_workflow)
    return result


def _diff(old: Any, new: Any, path: str, tolerance: float) -> list[tuple[str, str, str]]:
    """Recursively compare two outputs; returns (kind, path, message) differences."""
    diffs: list[tuple[str, str, str]] = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in old:
            if key not in new:
                diffs.append(("schema", f"{path}.{key}", f"missing field '{key}'"))
        for key in new:
            if key not in old:
                diffs.append(("other", f"{path}.{key}", "unexpected new field"))
        for key in old:
            if key in new:
                diffs.extend(_diff(old[key], new[key], f"{path}.{key}", tolerance))
        return diffs
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            diffs.append(("schema", path, f"list length changed {len(old)} -> {len(new)}"))
            return diffs
        for index, (old_item, new_item) in enumerate(zip(old, new, strict=True)):
            diffs.extend(_diff(old_item, new_item, f"{path}[{index}]", tolerance))
        return diffs
    if isinstance(old, bool) or isinstance(new, bool):
        if old != new:
            diffs.append(("other", path, f"{old!r} -> {new!r}"))
        return diffs
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        delta = abs(float(new) - float(old))
        if "score" in path.lower():
            if delta > tolerance:
                diffs.append(("score", path, f"|{new} - {old}| = {round(delta, 2)} > {tolerance}"))
        elif delta > 1e-9:
            diffs.append(("other", path, f"{old} -> {new}"))
        return diffs
    if isinstance(old, str) and isinstance(new, str):
        if old != new:
            if "decision" in path.lower():
                diffs.append(("decision", path, f"old={old} new={new}"))
            else:
                diffs.append(("other", path, f"{old!r} -> {new!r}"))
        return diffs
    if type(old) is not type(new):
        diffs.append(("schema", path, f"type changed {type(old).__name__} -> {type(new).__name__}"))
    return diffs


def _find_score(output: Any, path: str = "") -> float | None:
    if isinstance(output, dict):
        for key, value in output.items():
            if "score" in key.lower() and isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        for key, value in output.items():
            found = _find_score(value, f"{path}.{key}")
            if found is not None:
                return found
    elif isinstance(output, list):
        for item in output:
            found = _find_score(item, path)
            if found is not None:
                return found
    return None


def compare_generic(
    fixture: Fixture,
    simulation: SimulationResult,
    tolerance: float = 5.0,
) -> FixtureResult:
    """Compare recorded outputs with a generic simulation result using the five criteria."""
    reasons: list[str] = []
    diverging: list[str] = []
    schema_valid = True
    max_score_delta = 0.0

    new_output = simulation.output
    for sink, old_value in fixture.old_output.items():
        if sink not in new_output:
            schema_valid = False
            reasons.append(f"schema_invalid: missing output for node '{sink}'")
            continue
        for kind, path, message in _diff(old_value, new_output[sink], sink, tolerance):
            if kind == "schema":
                schema_valid = False
                reasons.append(f"schema_invalid: {message} ({path})")
            elif kind == "score":
                diverging.append(path)
                reasons.append(f"score_drift[{path}]: {message}")
                old_num = _find_score(old_value)
                new_num = _find_score(new_output[sink])
                if old_num is not None and new_num is not None:
                    max_score_delta = max(max_score_delta, abs(new_num - old_num))
            elif kind == "decision":
                reasons.append(f"decision_mismatch: {message} ({path})")
            else:
                diverging.append(path)
                reasons.append(f"output_mismatch[{path}]: {message}")

    # Live-mode merged evaluations are compared member by member against recorded outputs.
    for node_name, member_outputs in simulation.per_node_outputs.items():
        for member, value in member_outputs.items():
            recorded = fixture.node_outputs.get(member)
            if not isinstance(recorded, dict):
                continue
            for kind, path, message in _diff(recorded, value, f"{node_name}.{member}", tolerance):
                if kind == "schema":
                    schema_valid = False
                    reasons.append(f"schema_invalid: {message} ({path})")
                elif kind == "score":
                    diverging.append(member)
                    reasons.append(f"score_drift[{path}]: {message}")
                elif kind == "decision":
                    reasons.append(f"decision_mismatch: {message} ({path})")
                else:
                    diverging.append(path)
                    reasons.append(f"output_mismatch[{path}]: {message}")

    for error in simulation.errors:
        reasons.append(f"new_error: {error}")

    old_effects = canonical_effects(fixture.old_side_effects)
    new_effects = canonical_effects(simulation.side_effects)
    side_effects_ok = sorted(set(old_effects)) == sorted(set(new_effects))
    if not side_effects_ok:
        reasons.append(
            f"side_effect_mismatch: old={fixture.old_side_effects} new={simulation.side_effects}"
        )

    old_score = _find_score(fixture.old_output)
    new_score = _find_score(new_output)
    return FixtureResult(
        fixture_id=fixture.id,
        passed=not reasons,
        score_delta=round(max_score_delta, 2) if max_score_delta else (0.0 if old_score is not None else None),
        reasons=reasons,
        diverging_fields=sorted(set(diverging)),
        old_output=fixture.old_output,
        new_output=new_output,
        old_score=old_score,
        new_score=new_score,
        old_decision=None,
        new_decision=None,
        schema_valid=schema_valid,
        side_effects_ok=side_effects_ok,
        errors=list(simulation.errors),
    )
