from pathlib import Path

import pytest
from app.errors import PatchApplyError
from app.graph import compile_graph, dangling_references, find_dangling, is_llm_node, node_names
from app.models.patch import PatchOp
from app.patches.generator import propose_patch
from app.patches.ops import (
    apply_patch_ops,
    apply_patch_to_original,
    validate_patched_workflow,
)
from app.sources.file_source import FileSource

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def workflow() -> dict:
    return FileSource(REPO_ROOT / "data" / "workflows").get_workflow("wf_recruitment")


@pytest.fixture
def findings(workflow):
    from app.analyzer import analyze_workflow
    from app.config import load_settings
    from app.traces.synthetic_trace import SyntheticTraceSource

    settings = load_settings(database_url="sqlite:///:memory:")
    traces = SyntheticTraceSource(FileSource(REPO_ROOT / "data" / "workflows")).get_traces(
        "wf_recruitment", 100
    )
    findings, _, _ = analyze_workflow(workflow, traces, settings)
    return findings


def test_remove_node_redirects_incoming_edges(workflow):
    patched = apply_patch_ops(
        workflow, [PatchOp(op="remove_node", node="Summary B", redirect_to="Summary A")]
    )
    assert "Summary B" not in node_names(patched)
    graph = compile_graph(patched)
    assert graph.has_edge("Resume Trigger", "Summary A")
    assert not graph.has_edge("Resume Trigger", "Summary B")


def test_remove_node_requires_rewrite_for_expressions(workflow):
    patched = apply_patch_ops(
        workflow, [PatchOp(op="remove_node", node="Summary B", redirect_to="Summary A")]
    )
    # Fit still references Summary B through an expression -> dangling reference.
    assert len(dangling_references(patched)) == 1
    with pytest.raises(PatchApplyError):
        validate_patched_workflow(patched)


def test_rewrite_refs_updates_expressions(workflow):
    patched = apply_patch_ops(
        workflow,
        [
            PatchOp(op="remove_node", node="Summary B", redirect_to="Summary A"),
            PatchOp(op="rewrite_refs", **{"from": "Summary B", "to": "Summary A"}),
        ],
    )
    assert find_dangling(patched) == []
    assert "$node[\"Summary B\"]" not in str(patched)


def test_merge_llm_nodes_rewires_graph_and_combines_schema(workflow):
    ops = [
        PatchOp(op="merge_llm_nodes", nodes=["Skills", "Fit"], new_name="Skills+Fit"),
        PatchOp(op="rewrite_refs", **{"from": "Skills", "to": "Skills+Fit"}),
        PatchOp(op="rewrite_refs", **{"from": "Fit", "to": "Skills+Fit"}),
    ]
    patched = apply_patch_ops(workflow, ops)
    validate_patched_workflow(patched)
    nodes = {node["name"]: node for node in patched["nodes"]}
    assert "Skills+Fit" in nodes
    assert "Skills" not in nodes and "Fit" not in nodes
    merged = nodes["Skills+Fit"]
    assert merged["parameters"]["merged_from"] == ["Skills", "Fit"]
    assert set(merged["parameters"]["response_schema"]) == {"score"}
    graph = compile_graph(patched)
    assert graph.has_edge("Summary A", "Skills+Fit")
    assert graph.has_edge("Skills+Fit", "Notification")


def test_merge_rejects_non_llm_or_side_effect_nodes(workflow):
    with pytest.raises(PatchApplyError):
        apply_patch_ops(
            workflow, [PatchOp(op="merge_llm_nodes", nodes=["Skills", "Save Record"], new_name="X")]
        )


def test_dedupe_patch(workflow, findings):
    patch = propose_patch(workflow, findings, strategy="dedupe")
    assert patch.type == "DEDUPE"
    patched = apply_patch_ops(workflow, patch.ops)
    validate_patched_workflow(patched)
    assert sum(1 for n in patched["nodes"] if is_llm_node(n)) == 4
    assert "Summary B" not in node_names(patched)


def test_consolidate_attempt1_merges_all_three(workflow, findings):
    patch = propose_patch(workflow, findings, strategy="consolidate")
    assert patch.type == "CONSOLIDATE"
    patched = apply_patch_ops(workflow, patch.ops)
    validate_patched_workflow(patched)
    names = node_names(patched)
    assert "Skills+Experience+Fit" in names
    assert "Summary B" not in names
    assert sum(1 for n in patched["nodes"] if is_llm_node(n)) == 2


def test_consolidate_attempt2_keeps_experience_separate(workflow, findings):
    from app.patches.generator import build_patch

    patch = build_patch(
        workflow, findings, strategy="consolidate", merge_groups=[["Skills", "Fit"]]
    )
    patched = apply_patch_ops(workflow, patch.ops)
    validate_patched_workflow(patched)
    names = node_names(patched)
    assert "Skills+Fit" in names and "Experience" in names and "Summary A" in names
    assert sum(1 for n in patched["nodes"] if is_llm_node(n)) == 3
    assert len(names) == 7


def test_apply_patch_to_original_does_not_mutate_input(workflow, findings):
    patch = propose_patch(workflow, findings, strategy="consolidate")
    original_copy = str(workflow)
    patched = apply_patch_to_original(workflow, patch.ops)
    assert str(workflow) == original_copy
    assert patched is not workflow
