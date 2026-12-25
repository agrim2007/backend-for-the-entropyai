import copy
from pathlib import Path

from app.config import load_settings
from app.replay.fixtures import load_fixtures
from app.sources.file_source import FileSource
from app.validator.bad_patches import BAD_PATCHES, _remove_db_write
from app.validator.safety import safety_violations
from app.validator.suite import run_validator_suite

REPO_ROOT = Path(__file__).resolve().parents[2]


def _settings():
    return load_settings(database_url="sqlite:///:memory:")


def test_ten_bad_patches_are_defined():
    assert len(BAD_PATCHES) == 10
    categories = {
        "delete_required_node",
        "reverse_branch",
        "rename_field",
        "remove_db_write",
        "unauthorized_network_call",
        "change_scoring_prompt",
        "remove_retry",
        "merge_non_equivalent",
        "remove_schema_validation",
        "break_output_format",
    }
    assert {bad.category for bad in BAD_PATCHES} == categories


def test_validator_runs_all_ten_and_reports_honestly():
    settings = _settings()
    source = FileSource(settings.workflows_dir)
    workflow = source.get_workflow("wf_recruitment")
    fixtures = load_fixtures(settings)
    result = run_validator_suite(workflow, fixtures, settings)
    assert result.total == 10
    assert len(result.details) == 10
    # reported number equals the actual caught count (never hidden)
    assert result.caught == sum(1 for case in result.details if case.caught)
    assert result.caught == 10


def test_remove_save_record_is_rejected_for_side_effect_mismatch():
    settings = _settings()
    workflow = FileSource(settings.workflows_dir).get_workflow("wf_recruitment")
    candidate = _remove_db_write(copy.deepcopy(workflow))
    violations = safety_violations(workflow, candidate)
    assert "side_effect_node_removed: 'Save Record'" in violations
    result = run_validator_suite(workflow, load_fixtures(settings), settings)
    case = next(detail for detail in result.details if detail.category == "remove_db_write")
    assert case.caught
    assert "replay" in case.caught_by
    assert any("side_effect_mismatch" in reason for reason in case.reasons)


def test_remove_retry_caught_by_replay_and_safety():
    settings = _settings()
    workflow = FileSource(settings.workflows_dir).get_workflow("wf_recruitment")
    result = run_validator_suite(workflow, load_fixtures(settings), settings)
    case = next(detail for detail in result.details if detail.category == "remove_retry")
    assert case.caught
    assert "safety" in case.caught_by and "replay" in case.caught_by


def test_change_scoring_prompt_caught_by_replay():
    settings = _settings()
    workflow = FileSource(settings.workflows_dir).get_workflow("wf_recruitment")
    result = run_validator_suite(workflow, load_fixtures(settings), settings)
    case = next(detail for detail in result.details if detail.category == "change_scoring_prompt")
    assert case.caught
    assert "replay" in case.caught_by
