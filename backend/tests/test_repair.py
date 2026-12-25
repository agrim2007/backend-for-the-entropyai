import json
from pathlib import Path

from app.analyzer import analyze_workflow
from app.models.replay import RepairRunRequest
from app.patches.generator import propose_patch
from app.repair.loop import build_repair_prompt, run_repair_loop
from app.repair.repairer import RuleBasedRepairer
from app.replay.fairness import load_fairness_pairs
from app.replay.fixtures import load_heldout_fixtures, load_repair_fixtures
from app.services import EntropyAIService
from app.sources.file_source import FileSource
from app.traces.synthetic_trace import SyntheticTraceSource

REPO_ROOT = Path(__file__).resolve().parents[2]


class SpyRepairer:
    name = "spy-rule"

    def __init__(self):
        self.inner = RuleBasedRepairer()
        self.prompts: list[str] = []
        self.failure_ids: list[list[str]] = []

    def revise(self, workflow, patch, failures, prompt, findings):
        self.prompts.append(prompt)
        self.failure_ids.append([failure.fixture_id for failure in failures])
        return self.inner.revise(workflow, patch, failures, prompt, findings)

    def make_more_conservative(self, workflow, patch, findings):
        return self.inner.make_more_conservative(workflow, patch, findings)


class BrokenRepairer:
    name = "broken"

    def revise(self, workflow, patch, failures, prompt, findings):
        return None

    def make_more_conservative(self, workflow, patch, findings):
        return None


def _setup(settings):
    source = FileSource(settings.workflows_dir, settings.created_dir)
    workflow = source.get_workflow("wf_recruitment")
    traces = SyntheticTraceSource(source).get_traces("wf_recruitment", 100)
    findings, score, metrics = analyze_workflow(workflow, traces, settings)
    initial_patch = propose_patch(workflow, findings, strategy="consolidate")
    return workflow, findings, initial_patch


def test_attempt1_fails_three_fixtures_on_experience_and_attempt2_passes(settings):
    workflow, findings, initial_patch = _setup(settings)
    repair_fixtures = load_repair_fixtures(settings)
    heldout_fixtures = load_heldout_fixtures(settings)
    assert len(repair_fixtures) == 20 and len(heldout_fixtures) == 10
    spy = SpyRepairer()
    result = run_repair_loop(
        workflow,
        initial_patch,
        repair_fixtures,
        heldout_fixtures,
        findings,
        settings,
        spy,
    )
    assert result.final == "PASSED"
    assert len(result.attempts) == 2
    first, second = result.attempts
    assert first.repair_passed == 17 and first.repair_total == 20
    assert len(first.failures) == 3
    for failure in first.failures:
        assert "experience_score" in failure.diverging_fields
        assert failure.new_score is not None and failure.old_score is not None
        assert any("score_drift" in reason for reason in failure.reasons)
    drifts = sorted(
        abs(failure.new_output["experience_score"] - failure.old_output["experience_score"])
        for failure in first.failures
    )
    assert drifts == [9, 12, 15]
    assert second.repair_passed == 20 and second.repair_total == 20
    assert second.heldout_passed == 10 and second.heldout_total == 10
    assert second.outcome == "PASSED"


def test_demo_story_is_repeatable_three_times(settings):
    workflow, findings, initial_patch = _setup(settings)
    repair_fixtures = load_repair_fixtures(settings)
    heldout_fixtures = load_heldout_fixtures(settings)
    outcomes = []
    for _ in range(3):
        result = run_repair_loop(
            workflow,
            initial_patch,
            repair_fixtures,
            heldout_fixtures,
            findings,
            settings,
            RuleBasedRepairer(),
        )
        outcomes.append(
            (
                result.final,
                result.attempts[0].repair_passed,
                result.attempts[1].repair_passed,
                result.attempts[1].heldout_passed,
            )
        )
    assert outcomes == [("PASSED", 17, 20, 10)] * 3


def test_heldout_data_never_reaches_repair_prompt(settings):
    workflow, findings, initial_patch = _setup(settings)
    repair_fixtures = load_repair_fixtures(settings)
    heldout_fixtures = load_heldout_fixtures(settings)
    spy = SpyRepairer()
    run_repair_loop(
        workflow,
        initial_patch,
        repair_fixtures,
        heldout_fixtures,
        findings,
        settings,
        spy,
    )
    assert spy.prompts, "repairer should have been asked to revise once"
    prompt = spy.prompts[0]
    for fixture in heldout_fixtures:
        assert fixture.id not in prompt
        assert fixture.input["resume_text"] not in prompt
        assert str(fixture.old_output["final_score"]) not in prompt
    for ids in spy.failure_ids:
        assert ids and all(
            any(fx.id == fixture_id for fx in repair_fixtures) for fixture_id in ids
        )

    # Direct prompt builder check as well
    outcome_failures = [
        failure
        for failure in run_repair_loop(
            workflow,
            initial_patch,
            repair_fixtures,
            heldout_fixtures,
            findings,
            settings,
            RuleBasedRepairer(),
        ).attempts[0].failures
    ]
    built = build_repair_prompt(workflow, initial_patch, outcome_failures, findings)
    for fixture in heldout_fixtures:
        assert fixture.id not in built
        assert fixture.input["resume_text"] not in built


def test_failed_repair_ends_in_failed_with_reason(settings):
    workflow, findings, initial_patch = _setup(settings)
    result = run_repair_loop(
        workflow,
        initial_patch,
        load_repair_fixtures(settings),
        load_heldout_fixtures(settings),
        findings,
        settings,
        BrokenRepairer(),
    )
    assert result.final == "FAILED"
    assert "Repairer could not produce" in result.reason
    assert len(result.attempts) == 1


def test_fairness_check_pairs(settings):
    from app.replay.fairness import check_fairness

    workflow, findings, initial_patch = _setup(settings)
    repair_fixtures = load_repair_fixtures(settings)
    heldout_fixtures = load_heldout_fixtures(settings)
    result = run_repair_loop(
        workflow,
        initial_patch,
        repair_fixtures,
        heldout_fixtures,
        findings,
        settings,
        RuleBasedRepairer(),
    )
    pairs = load_fairness_pairs(settings)
    assert len(pairs) == 4
    summary = check_fairness(workflow, result.patch, pairs, settings)
    assert summary.total == 4 and summary.passed == 4
    assert all(pair.score_delta <= 2 and pair.decision_equal for pair in summary.pairs)


def test_repair_run_service_persists_attempts(settings):
    svc = EntropyAIService(settings)
    started = svc.start_repair_run(RepairRunRequest(workflow_id="wf_recruitment"))
    result = svc.execute_repair_run(started.run_id)
    assert result.status == "PASSED"
    stored = svc.get_repair_run(started.run_id)
    assert stored.final == "PASSED"
    assert len(stored.attempts) == 2
    assert json.dumps(stored.model_dump()) != ""
