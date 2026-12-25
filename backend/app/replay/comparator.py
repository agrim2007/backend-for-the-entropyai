"""Replay comparator: the five pass criteria for one fixture."""

from __future__ import annotations

from app.models.replay import Fixture, FixtureResult
from app.replay.stubs import canonical_effects

NUMERIC_FIELDS = ("skills_score", "experience_score", "fit_score")
REQUIRED_FIELDS = (
    "summary",
    "skills_score",
    "experience_score",
    "fit_score",
    "final_score",
    "decision",
)


def validate_output_schema(output: dict) -> list[str]:
    """Return schema problems for a workflow output (empty list means valid)."""
    problems: list[str] = []
    for field in REQUIRED_FIELDS:
        if field not in output:
            problems.append(f"missing field '{field}'")
    if "summary" in output and not isinstance(output["summary"], str):
        problems.append("field 'summary' must be a string")
    for field in (*NUMERIC_FIELDS, "final_score"):
        if field in output:
            value = output[field]
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                problems.append(f"field '{field}' must be a number")
            elif field != "final_score" and not (0 <= float(value) <= 100):
                problems.append(f"field '{field}' out of range 0-100 ({value})")
    if "decision" in output and output["decision"] not in ("shortlist", "reject"):
        problems.append(f"decision must be 'shortlist' or 'reject' (got {output['decision']!r})")
    return problems


def compare_fixture(
    fixture: Fixture,
    new_output: dict,
    new_side_effects: list[dict],
    errors: list[str],
    tolerance: float = 5.0,
) -> FixtureResult:
    """Compare old recorded output with the candidate result using the five pass criteria."""
    reasons: list[str] = []
    diverging: list[str] = []

    old_output = fixture.old_output
    old_score = old_output.get("final_score")
    new_score = new_output.get("final_score")
    old_decision = old_output.get("decision")
    new_decision = new_output.get("decision")

    schema_problems = validate_output_schema(new_output)
    schema_valid = not schema_problems
    for problem in schema_problems:
        reasons.append(f"schema_invalid: {problem}")

    for error in errors:
        reasons.append(f"new_error: {error}")

    if isinstance(old_score, (int, float)) and isinstance(new_score, (int, float)):
        score_delta = abs(float(new_score) - float(old_score))
        for field in (*NUMERIC_FIELDS, "final_score"):
            old_value = old_output.get(field)
            new_value = new_output.get(field)
            if not (isinstance(old_value, (int, float)) and isinstance(new_value, (int, float))):
                continue
            delta = abs(float(new_value) - float(old_value))
            if delta > 1.0 and field != "final_score":
                diverging.append(field)
            if delta > tolerance:
                reasons.append(
                    f"score_drift[{field}]: |{new_value} - {old_value}| = {round(delta, 2)} > {tolerance}"
                )
    else:
        score_delta = None
        if not isinstance(new_score, (int, float)):
            reasons.append("score_drift: new final_score missing")

    if old_decision != new_decision:
        reasons.append(f"decision_mismatch: old={old_decision} new={new_decision}")

    side_effects_ok = canonical_effects(fixture.old_side_effects) == canonical_effects(
        new_side_effects
    )
    if not side_effects_ok:
        reasons.append(
            f"side_effect_mismatch: old={fixture.old_side_effects} new={new_side_effects}"
        )

    return FixtureResult(
        fixture_id=fixture.id,
        passed=not reasons,
        score_delta=score_delta,
        reasons=reasons,
        diverging_fields=sorted(set(diverging)),
        old_output=old_output,
        new_output=new_output,
        old_score=float(old_score) if isinstance(old_score, (int, float)) else None,
        new_score=float(new_score) if isinstance(new_score, (int, float)) else None,
        old_decision=old_decision if isinstance(old_decision, str) else None,
        new_decision=new_decision if isinstance(new_decision, str) else None,
        schema_valid=schema_valid,
        side_effects_ok=side_effects_ok,
        errors=list(errors),
    )
