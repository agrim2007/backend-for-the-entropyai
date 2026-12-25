import json
from pathlib import Path

from app.analyzer import analyze_workflow
from app.config import load_settings
from app.models.workflow import Trace
from app.replay.fairness import load_fairness_pairs
from app.replay.fixtures import load_heldout_fixtures, load_repair_fixtures
from app.sources.file_source import FileSource

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_fixture_sets_have_expected_counts_and_labels():
    settings = load_settings(database_url="sqlite:///:memory:")
    repair = load_repair_fixtures(settings)
    heldout = load_heldout_fixtures(settings)
    pairs = load_fairness_pairs(settings)
    assert len(repair) == 20
    assert len(heldout) == 10
    assert len(pairs) == 4
    all_fixtures = repair + heldout
    assert all(fx.source in ("real", "synthetic") for fx in all_fixtures)
    assert all(fx.split == "repair" for fx in repair)
    assert all(fx.split == "heldout" for fx in heldout)
    assert all(fx.meta.get("source") is None for fx in all_fixtures)
    fragile = [fx for fx in repair if fx.meta.get("experience_fragile")]
    assert sorted(fx.meta["expected_drift"] for fx in fragile) == [9, 12, 15]
    for pair_id, fixture_a, fixture_b in pairs:
        assert fixture_a.pair_id == pair_id == fixture_b.pair_id
        assert fixture_a.input["resume_text"] != fixture_b.input["resume_text"]
        assert fixture_a.old_output == fixture_b.old_output


def test_three_sample_workflows_exist():
    source = FileSource(REPO_ROOT / "data" / "workflows")
    ids = {meta.id for meta in source.list_workflows()}
    assert {"wf_recruitment", "wf_loop", "wf_dead_node"}.issubset(ids)


def test_cached_snapshot_is_redacted_and_analyzable_offline():
    path = REPO_ROOT / "data" / "snapshots" / "recruitment_snapshot.json"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    workflow = snapshot["workflow"]
    traces = [Trace.model_validate(item) for item in snapshot["traces"]]
    assert "example.com" not in json.dumps(workflow)
    assert workflow["versionId"] == "v1-2026-01-10"
    assert "example.com" not in json.dumps(snapshot)
    assert json.dumps(snapshot).count("***REDACTED***") > 0
    settings = load_settings(database_url="sqlite:///:memory:")
    findings, score, metrics = analyze_workflow(workflow, traces, settings)
    assert score.score == 48
    assert metrics.executions_used == 45
    assert any(finding.type.value == "DUPLICATE_LLM" for finding in findings)
