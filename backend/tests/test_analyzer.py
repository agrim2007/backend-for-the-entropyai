from pathlib import Path

from app.analyzer import analyze_workflow
from app.config import load_settings
from app.models.core import FindingType
from app.sources.file_source import FileSource
from app.traces.synthetic_trace import SyntheticTraceSource

REPO_ROOT = Path(__file__).resolve().parents[2]


def _context(workflow_id: str):
    settings = load_settings(database_url="sqlite:///:memory:")
    source = FileSource(REPO_ROOT / "data" / "workflows")
    workflow = source.get_workflow(workflow_id)
    traces = SyntheticTraceSource(source).get_traces(workflow_id, 100)
    findings, score, metrics = analyze_workflow(workflow, traces, settings)
    return workflow, traces, findings, score, metrics


def test_recruitment_findings_and_score():
    workflow, traces, findings, score, metrics = _context("wf_recruitment")
    by_type = {}
    for finding in findings:
        by_type.setdefault(finding.type, []).append(finding)
    assert len(traces) == 50
    assert metrics.executions_used == 45
    assert metrics.executions_ignored == 5
    dup = by_type[FindingType.DUPLICATE_LLM][0]
    assert dup.nodes == ["Summary A", "Summary B"]
    assert dup.evidence["identical_runs"] == 45
    assert dup.evidence["total_runs"] == 45
    merge = by_type[FindingType.MERGE_CANDIDATE][0]
    assert set(merge.nodes) == {"Skills", "Experience", "Fit"}
    retry = by_type[FindingType.RETRY_HEAVY][0]
    assert retry.evidence["retry_rate"] == 0.1
    hidden = by_type[FindingType.HIDDEN_DEPENDENCY]
    assert {f.nodes[0] for f in hidden} == {"Summary B", "Skills", "Experience", "Fit"}
    assert score.score == 48
    assert score.band == "yellow"
    assert round(score.R, 2) == 0.60
    assert round(score.F, 2) == 0.50
    assert round(score.C, 2) == 0.40
    assert round(score.M, 4) == round(4 / 9, 4)


def test_dead_node_is_flagged_not_executed():
    workflow, traces, findings, score, metrics = _context("wf_dead_node")
    dead = [f for f in findings if f.type == FindingType.DEAD_NODE]
    assert [f.nodes for f in dead] == [["Manual Review Notification"]]
    assert dead[0].evidence["runs_executed"] == 0
    assert dead[0].evidence["runs_sampled"] == 45
    assert all(
        run.node_name != "Manual Review Notification" for t in traces for run in t.node_runs
    )
