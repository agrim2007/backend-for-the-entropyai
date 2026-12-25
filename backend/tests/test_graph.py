from pathlib import Path

from app.graph import (
    check_scope,
    compile_graph,
    dangling_references,
    extract_expression_refs,
    find_dangling,
    hidden_references,
    is_llm_node,
    rewrite_refs_in_text,
)
from app.sources.file_source import FileSource

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_compile_graph_edges_and_metadata():
    source = FileSource(REPO_ROOT / "data" / "workflows")
    workflow = source.get_workflow("wf_recruitment")
    graph = compile_graph(workflow)
    assert graph.number_of_nodes() == 9
    assert graph.has_edge("Resume Trigger", "Extract Text")
    assert graph.has_edge("Summary A", "Skills")
    assert graph.has_edge("Notification", "Save Record")
    assert check_scope(graph) == "OK"
    llm_nodes = [n for n in workflow["nodes"] if is_llm_node(n)]
    assert len(llm_nodes) == 5


def test_loop_workflow_is_out_of_scope():
    source = FileSource(REPO_ROOT / "data" / "workflows")
    workflow = source.get_workflow("wf_loop")
    assert check_scope(compile_graph(workflow)) == "OUT_OF_SCOPE"


def test_expression_reference_extraction():
    text = '{{ $node["Summary B"].json["summary"] }} and {{ $node[\'Extract Text\'].json["text"] }}'
    assert extract_expression_refs(text) == ["Summary B", "Extract Text"]


def test_hidden_references_on_recruitment_workflow():
    source = FileSource(REPO_ROOT / "data" / "workflows")
    workflow = source.get_workflow("wf_recruitment")
    hidden = hidden_references(workflow)
    assert set(hidden) == {"Summary B", "Skills", "Experience", "Fit"}
    assert hidden["Summary B"] == ["Extract Text"]
    assert "Summary B" in hidden["Fit"]


def test_rewrite_and_dangling_detection():
    workflow = {
        "nodes": [
            {"name": "A", "type": "n8n-nodes-base.code", "parameters": {}},
            {"name": "B", "type": "n8n-nodes-base.code", "parameters": {"x": '{{ $node["A"].json }}'}},
        ],
        "connections": {},
    }
    assert find_dangling(workflow) == []
    workflow["nodes"] = [workflow["nodes"][1]]
    dangling = dangling_references(workflow)
    assert len(dangling) == 1
    assert dangling[0]["reference"] == "A"
    assert rewrite_refs_in_text('$node["A"].json', "A", "C") == '$node["C"].json'
