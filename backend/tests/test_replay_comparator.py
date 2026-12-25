from app.models.replay import Fixture
from app.replay.comparator import compare_fixture, validate_output_schema

OLD_OUTPUT = {
    "summary": "Good candidate",
    "skills_score": 80,
    "experience_score": 75,
    "fit_score": 78,
    "final_score": 77.75,
    "decision": "shortlist",
}
SIDE_EFFECTS = [
    {"type": "email", "target": "candidate", "count": 1},
    {"type": "db_write", "target": "candidates", "count": 1},
]


def _fixture() -> Fixture:
    return Fixture(
        id="fx_test",
        split="repair",
        source="synthetic",
        input={"resume_text": "test"},
        old_output=OLD_OUTPUT,
        old_side_effects=SIDE_EFFECTS,
    )


def test_matching_output_passes():
    result = compare_fixture(_fixture(), dict(OLD_OUTPUT), SIDE_EFFECTS, [])
    assert result.passed
    assert result.reasons == []
    assert result.score_delta == 0


def test_criterion_score_tolerance_fails():
    new_output = {**OLD_OUTPUT, "final_score": 84.0}
    result = compare_fixture(_fixture(), new_output, SIDE_EFFECTS, [])
    assert not result.passed
    assert any(reason.startswith("score_drift") for reason in result.reasons)
    assert result.score_delta == 6.25


def test_criterion_component_drift_fails():
    new_output = {**OLD_OUTPUT, "experience_score": 86.0}
    result = compare_fixture(_fixture(), new_output, SIDE_EFFECTS, [])
    assert not result.passed
    assert "experience_score" in result.diverging_fields
    assert any("score_drift[experience_score]" in reason for reason in result.reasons)


def test_criterion_decision_mismatch_fails():
    new_output = {**OLD_OUTPUT, "decision": "reject"}
    result = compare_fixture(_fixture(), new_output, SIDE_EFFECTS, [])
    assert not result.passed
    assert any(reason.startswith("decision_mismatch") for reason in result.reasons)


def test_criterion_schema_invalid_fails():
    new_output = {k: v for k, v in OLD_OUTPUT.items() if k != "summary"}
    result = compare_fixture(_fixture(), new_output, SIDE_EFFECTS, [])
    assert not result.passed
    assert not result.schema_valid
    assert any(reason.startswith("schema_invalid") for reason in result.reasons)
    assert validate_output_schema(OLD_OUTPUT) == []


def test_criterion_side_effect_mismatch_fails():
    new_effects = [{"type": "email", "target": "candidate", "count": 1}]
    result = compare_fixture(_fixture(), dict(OLD_OUTPUT), new_effects, [])
    assert not result.passed
    assert not result.side_effects_ok
    assert any(reason.startswith("side_effect_mismatch") for reason in result.reasons)


def test_criterion_new_errors_fail():
    result = compare_fixture(_fixture(), dict(OLD_OUTPUT), SIDE_EFFECTS, ["upstream timeout"])
    assert not result.passed
    assert any(reason.startswith("new_error") for reason in result.reasons)
