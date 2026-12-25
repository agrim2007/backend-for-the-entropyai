"""Mock evaluation of a candidate workflow on one fixture (offline-safe, deterministic)."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from app.graph import is_llm_node, is_side_effect_node
from app.models.replay import Fixture
from app.replay.stubs import stub_side_effects

DEFAULT_WEIGHTS = {"skills": 0.4, "experience": 0.35, "fit": 0.25}
DEFAULT_THRESHOLD = 70.0
PROMPT_CHANGE_SHIFT = 20.0


@dataclass
class SimulationResult:
    output: dict = field(default_factory=dict)
    side_effects: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    per_node_outputs: dict = field(default_factory=dict)


def field_for_member(name: str) -> str | None:
    """Map a recorded LLM node name to the output field it contributes."""
    lowered = name.lower()
    if "summary" in lowered:
        return "summary"
    if "skill" in lowered:
        return "skills_score"
    if "experience" in lowered:
        return "experience_score"
    if "fit" in lowered:
        return "fit_score"
    return None


def _scoring_config(base: dict, candidate: dict) -> dict:
    def find(workflow: dict) -> dict:
        for node in workflow.get("nodes", []):
            params = node.get("parameters") or {}
            if isinstance(params.get("scoring"), dict):
                return params
        return {}

    return find(candidate) or find(base) or {}


def _prompt_changed(base_node: dict, candidate_node: dict) -> bool:
    base_params = base_node.get("parameters") or {}
    cand_params = candidate_node.get("parameters") or {}
    for key in ("text", "model", "temperature"):
        if base_params.get(key) != cand_params.get(key):
            return True
    return False


def _corrupt_mixed_output(recorded: dict) -> dict:
    """Non-equivalent merge: return a schema-invalid mixture instead of matching fields."""
    summary_value: object = 0
    score_value: object = "invalid"
    out: dict = {}
    for name, value in recorded.items():
        if isinstance(value, dict) and "summary" in value:
            out[name] = {"summary": summary_value}
        elif isinstance(value, dict) and "score" in value:
            out[name] = {"score": score_value}
        else:
            out[name] = value
    return out


def _has_retry_enabled(node: dict) -> bool:
    params = node.get("parameters") or {}
    return bool(node.get("retryOnFail") or params.get("retryOnFail"))


def simulate_workflow(
    base_workflow: dict,
    candidate_workflow: dict,
    fixture: Fixture,
    live_merged_outputs: dict[str, dict] | None = None,
) -> SimulationResult:
    """Simulate a candidate workflow on one fixture using recorded outputs and mock rules."""
    result = SimulationResult()
    base_nodes = {node["name"]: node for node in base_workflow.get("nodes", [])}
    fields: dict[str, object] = {}
    transient_node = fixture.meta.get("transient_error_node")

    for node in candidate_workflow.get("nodes", []):
        name = node["name"]
        params = node.get("parameters") or {}
        if transient_node == name and not _has_retry_enabled(node):
            result.errors.append(f"transient error on '{name}' was not retried (retry disabled)")
        if not is_llm_node(node):
            continue
        merged_from = params.get("merged_from")
        if isinstance(merged_from, list) and merged_from:
            recorded: dict[str, dict] = {}
            for member in merged_from:
                value = fixture.node_outputs.get(member)
                if isinstance(value, dict):
                    recorded[member] = copy.deepcopy(value)
            if live_merged_outputs and name in live_merged_outputs:
                live = live_merged_outputs[name]
                for member in merged_from:
                    member_field = field_for_member(member)
                    if member_field and isinstance(live, dict):
                        value = live if member_field == "summary" else live
                        recorded[member] = value
            kinds = {
                ("summary" if "summary" in value else "score" if "score" in value else "other")
                for value in recorded.values()
            }
            if len(kinds) > 1:
                recorded = _corrupt_mixed_output(recorded)
            if (
                "Experience" in merged_from
                and len(merged_from) > 1
                and fixture.meta.get("experience_fragile")
                and "Experience" in recorded
                and isinstance(recorded["Experience"], dict)
                and isinstance(recorded["Experience"].get("score"), (int, float))
            ):
                drift = float(fixture.meta.get("expected_drift", 10))
                recorded["Experience"]["score"] = recorded["Experience"]["score"] + drift
            for member, value in recorded.items():
                field_name = field_for_member(member)
                if field_name and isinstance(value, dict) and field_name in value:
                    fields[field_name] = value[field_name]
                elif field_name and field_name == "summary" and isinstance(value, dict):
                    fields[field_name] = value.get("summary")
                elif field_name and isinstance(value, dict) and "score" in value:
                    fields[field_name] = value["score"]
        else:
            recorded = fixture.node_outputs.get(name)
            if not isinstance(recorded, dict):
                result.errors.append(f"missing recorded output for LLM node '{name}'")
                continue
            if name in base_nodes and _prompt_changed(base_nodes[name], node):
                recorded = copy.deepcopy(recorded)
                if "score" in recorded and isinstance(recorded["score"], (int, float)):
                    recorded["score"] = min(100.0, recorded["score"] + PROMPT_CHANGE_SHIFT)
            field_name = field_for_member(name)
            if field_name == "summary":
                fields[field_name] = recorded.get("summary")
            elif field_name and "score" in recorded:
                fields[field_name] = recorded["score"]

    scoring = _scoring_config(base_workflow, candidate_workflow)
    scoring_cfg = scoring.get("scoring") if isinstance(scoring.get("scoring"), dict) else {}
    weights = {**DEFAULT_WEIGHTS, **(scoring_cfg.get("weights") or {})}
    threshold = float(scoring_cfg.get("shortlist_threshold", DEFAULT_THRESHOLD))

    skills = fields.get("skills_score")
    experience = fields.get("experience_score")
    fit = fields.get("fit_score")
    final_score: float | None = None
    decision: str | None = None
    if all(isinstance(value, (int, float)) for value in (skills, experience, fit)):
        final_score = round(
            float(weights["skills"]) * float(skills)
            + float(weights["experience"]) * float(experience)
            + float(weights["fit"]) * float(fit),
            2,
        )
        decision = "shortlist" if final_score >= threshold else "reject"
    else:
        result.errors.append("missing score fields for aggregation")

    output: dict = {
        "summary": fields.get("summary", ""),
        "skills_score": skills,
        "experience_score": experience,
        "fit_score": fit,
        "final_score": final_score,
        "decision": decision,
    }
    output_format = str(scoring.get("output_format", "standard"))
    if output_format == "uppercase_decision" and isinstance(decision, str):
        output["decision"] = decision.upper()
    elif output_format == "flat":
        output = {"score": final_score, "decision": decision}
    field_renames = scoring.get("field_renames")
    if isinstance(field_renames, dict):
        for old, new in field_renames.items():
            if old in output:
                output[new] = output.pop(old)

    result.output = output
    result.side_effects = stub_side_effects(candidate_workflow)
    return result


def candidate_has_side_effect_node(workflow: dict) -> bool:
    """Return True when any node in the workflow is a side-effect node."""
    return any(is_side_effect_node(node) for node in workflow.get("nodes", []))
