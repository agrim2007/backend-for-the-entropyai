"""Generate deterministic sample workflows, fixtures, fairness pairs and offline snapshots."""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.redact import redact_data  # noqa: E402
from app.sources.file_source import FileSource  # noqa: E402
from app.traces.synthetic_trace import SyntheticTraceSource  # noqa: E402

WORKFLOWS_DIR = ROOT / "data" / "workflows"
FIXTURES_DIR = ROOT / "data" / "fixtures"
SNAPSHOTS_DIR = ROOT / "data" / "snapshots"
N8N_DIR = ROOT / "n8n"

WEIGHTS = {"skills": 0.4, "experience": 0.35, "fit": 0.25}
THRESHOLD = 70


def _edge(node: str) -> dict:
    return {"node": node, "type": "main", "index": 0}


def _conn(*nodes: str) -> dict:
    return {"main": [[_edge(node) for node in nodes]]}


def recruitment_workflow() -> dict:
    summary_text = (
        "Summarize the candidate resume below in 3 concise bullet points.\n\n"
        'Resume: {{ $node["Extract Text"].json["text"] }}'
    )
    skills_text = (
        "Evaluate the candidate's skills for the role on a scale of 0 to 100, "
        "using only the resume text.\n\n"
        'Resume: {{ $node["Extract Text"].json["text"] }}'
    )
    experience_text = (
        "Evaluate the candidate's work experience for the role on a scale of 0 to 100, "
        "using only the resume text.\n\n"
        'Resume: {{ $node["Extract Text"].json["text"] }}'
    )
    fit_text = (
        "Evaluate the candidate's overall fit for the role on a scale of 0 to 100, "
        "using only the resume text.\n\n"
        'Resume: {{ $node["Extract Text"].json["text"] }}\n\n'
        'Summary: {{ $node["Summary B"].json["summary"] }}'
    )

    def llm_node(node_id: str, name: str, task: str, text: str, schema: dict, retry: bool) -> dict:
        node = {
            "id": node_id,
            "name": name,
            "type": "@n8n/n8n-nodes-langchain.chainLlm",
            "position": [500, 200],
            "parameters": {
                "task": task,
                "text": text,
                "model": "gpt-4o-mini",
                "temperature": 0.2,
                "response_schema": schema,
            },
        }
        if retry:
            node["retryOnFail"] = True
        return node

    nodes = [
        {
            "id": "n1",
            "name": "Resume Trigger",
            "type": "n8n-nodes-base.manualTrigger",
            "position": [80, 300],
            "parameters": {"target_role": "Backend Engineer"},
        },
        {
            "id": "n2",
            "name": "Extract Text",
            "type": "n8n-nodes-base.code",
            "position": [260, 300],
            "parameters": {"jsCode": "return [{ json: { text: $json.resume_text } }];"},
        },
        llm_node("n3", "Summary A", "summarize", summary_text, {"summary": "string"}, False),
        llm_node("n4", "Summary B", "summarize", summary_text, {"summary": "string"}, False),
        llm_node("n5", "Skills", "evaluate", skills_text, {"score": "number"}, True),
        llm_node("n6", "Experience", "evaluate", experience_text, {"score": "number"}, True),
        llm_node("n7", "Fit", "evaluate", fit_text, {"score": "number"}, True),
        {
            "id": "n8",
            "name": "Notification",
            "type": "n8n-nodes-base.emailSend",
            "position": [900, 300],
            "parameters": {
                "to": "hiring@example.com",
                "subject": "Screening result",
                "message": 'Candidate scored {{ $node["Experience"].json["score"] }}',
            },
        },
        {
            "id": "n9",
            "name": "Save Record",
            "type": "n8n-nodes-base.postgres",
            "position": [1080, 300],
            "parameters": {
                "operation": "insert",
                "table": "candidates",
                "scoring": {
                    "weights": WEIGHTS,
                    "shortlist_threshold": THRESHOLD,
                },
                "schema_validation": True,
                "output_format": "standard",
                "payload_note": 'Saved after notification {{ $node["Notification"].json["sent"] }}',
            },
        },
    ]
    connections = {
        "Resume Trigger": _conn("Extract Text", "Summary B"),
        "Extract Text": _conn("Summary A"),
        "Summary A": _conn("Skills", "Experience", "Fit"),
        "Summary B": _conn("Notification"),
        "Skills": _conn("Notification"),
        "Experience": _conn("Notification"),
        "Fit": _conn("Notification"),
        "Notification": _conn("Save Record"),
    }
    return {
        "id": "wf_recruitment",
        "name": "Recruitment Screening",
        "active": False,
        "versionId": "v1-2026-01-10",
        "createdAt": "2026-01-01T09:00:00Z",
        "updatedAt": "2026-01-10T09:00:00Z",
        "settings": {"executionOrder": "v1", "saveDataSuccessExecution": "all"},
        "nodes": nodes,
        "connections": connections,
    }


def loop_workflow() -> dict:
    nodes = [
        {
            "id": "l1",
            "name": "Batch Trigger",
            "type": "n8n-nodes-base.manualTrigger",
            "position": [80, 300],
            "parameters": {},
        },
        {
            "id": "l2",
            "name": "Split In Batches",
            "type": "n8n-nodes-base.splitInBatches",
            "position": [260, 300],
            "parameters": {"batchSize": 10},
        },
        {
            "id": "l3",
            "name": "Enrich Lead",
            "type": "@n8n/n8n-nodes-langchain.chainLlm",
            "position": [460, 300],
            "parameters": {
                "task": "enrich",
                "text": "Enrich the lead with company details.",
                "model": "gpt-4o-mini",
                "temperature": 0.2,
                "response_schema": {"summary": "string"},
            },
        },
        {
            "id": "l4",
            "name": "Merge Results",
            "type": "n8n-nodes-base.code",
            "position": [660, 300],
            "parameters": {"jsCode": "return items;"},
        },
        {
            "id": "l5",
            "name": "Save Enriched",
            "type": "n8n-nodes-base.postgres",
            "position": [860, 460],
            "parameters": {"operation": "insert", "table": "leads"},
        },
    ]
    connections = {
        "Batch Trigger": _conn("Split In Batches"),
        "Split In Batches": _conn("Enrich Lead"),
        "Enrich Lead": _conn("Merge Results"),
        "Merge Results": _conn("Split In Batches", "Save Enriched"),
    }
    return {
        "id": "wf_loop",
        "name": "Batch Lead Enrichment (loop)",
        "active": False,
        "versionId": "v1-2026-01-12",
        "createdAt": "2026-01-05T09:00:00Z",
        "updatedAt": "2026-01-12T09:00:00Z",
        "nodes": nodes,
        "connections": connections,
    }


def dead_node_workflow() -> dict:
    nodes = [
        {
            "id": "d1",
            "name": "Ticket Trigger",
            "type": "n8n-nodes-base.manualTrigger",
            "position": [80, 300],
            "parameters": {},
        },
        {
            "id": "d2",
            "name": "Classify Ticket",
            "type": "@n8n/n8n-nodes-langchain.chainLlm",
            "position": [280, 300],
            "parameters": {
                "task": "classify",
                "text": "Classify the support ticket and draft a short reply.",
                "model": "gpt-4o-mini",
                "temperature": 0.2,
                "response_schema": {"summary": "string"},
            },
        },
        {
            "id": "d3",
            "name": "Manual Review Notification",
            "type": "n8n-nodes-base.emailSend",
            "position": [520, 120],
            "parameters": {"to": "review@example.com", "subject": "Manual review needed?"},
        },
        {
            "id": "d4",
            "name": "Send Reply",
            "type": "n8n-nodes-base.emailSend",
            "position": [520, 420],
            "parameters": {"to": "customer@example.com", "subject": "Re: your ticket"},
        },
        {
            "id": "d5",
            "name": "Save Ticket",
            "type": "n8n-nodes-base.postgres",
            "position": [760, 420],
            "parameters": {"operation": "insert", "table": "tickets"},
        },
    ]
    connections = {
        "Ticket Trigger": _conn("Classify Ticket"),
        "Classify Ticket": _conn("Manual Review Notification", "Send Reply"),
        "Send Reply": _conn("Save Ticket"),
    }
    return {
        "id": "wf_dead_node",
        "name": "Support Ticket Triage",
        "active": False,
        "versionId": "v1-2026-01-15",
        "createdAt": "2026-01-08T09:00:00Z",
        "updatedAt": "2026-01-15T09:00:00Z",
        "nodes": nodes,
        "connections": connections,
    }


TAGS = [
    "backend_resume",
    "frontend_resume",
    "data_resume",
    "devops_resume",
    "ml_resume",
    "mobile_resume",
    "qa_resume",
    "security_resume",
    "platform_resume",
    "analytics_resume",
]
FRAGILE_DRIFT = {3: 9, 8: 12, 13: 15}
TRANSIENT_ERROR_FIXTURES = {5, 15}


def _resume_text(index: int) -> str:
    return (
        f"Synthetic candidate resume #{index}. "
        "Five years building backend services, APIs and data pipelines; "
        "led small teams and shipped reliable systems."
    )


def _scores(index: int) -> tuple[int, int, int]:
    rng = random.Random(1000 + index)
    skills = rng.randint(62, 92)
    experience = rng.randint(60, 90)
    fit = rng.randint(60, 92)
    if index % 4 == 0:
        skills -= 14
        experience -= 14
        fit -= 12
    return max(skills, 20), max(experience, 20), max(fit, 20)


def _aggregate(skills: int, experience: int, fit: int) -> tuple[float, str]:
    final = round(
        WEIGHTS["skills"] * skills + WEIGHTS["experience"] * experience + WEIGHTS["fit"] * fit, 2
    )
    return final, ("shortlist" if final >= THRESHOLD else "reject")


def make_fixture(index: int, split: str, pair_id: str | None = None, tag: str | None = None) -> dict:
    tag = tag or TAGS[(index - 1) % len(TAGS)]
    skills, experience, fit = _scores(index)
    final, decision = _aggregate(skills, experience, fit)
    summary = f"Candidate {index}: {TAGS[(index - 1) % len(TAGS)]} with relevant project experience."
    meta: dict = {"experience_fragile": False, "expected_drift": 0}
    if index in FRAGILE_DRIFT:
        meta = {"experience_fragile": True, "expected_drift": FRAGILE_DRIFT[index]}
    if index in TRANSIENT_ERROR_FIXTURES:
        meta["transient_error_node"] = "Fit"
    return {
        "id": f"fx_{index:03d}_{tag}",
        "split": split,
        "source": "synthetic",
        "pair_id": pair_id,
        "label": tag,
        "input": {
            "resume_text": _resume_text(index),
            "role": "Backend Engineer",
            "candidate_name": "***REDACTED***",
        },
        "node_outputs": {
            "Summary A": {"summary": summary},
            "Summary B": {"summary": summary},
            "Skills": {"score": skills},
            "Experience": {"score": experience},
            "Fit": {"score": fit},
        },
        "old_output": {
            "summary": summary,
            "skills_score": skills,
            "experience_score": experience,
            "fit_score": fit,
            "final_score": final,
            "decision": decision,
        },
        "old_side_effects": [
            {"type": "email", "target": "candidate", "count": 1},
            {"type": "db_write", "target": "candidates", "count": 1},
        ],
        "meta": meta,
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> None:
    (FIXTURES_DIR / "repair").mkdir(parents=True, exist_ok=True)
    (FIXTURES_DIR / "heldout").mkdir(parents=True, exist_ok=True)
    (FIXTURES_DIR / "fairness").mkdir(parents=True, exist_ok=True)

    write_json(WORKFLOWS_DIR / "recruitment.json", recruitment_workflow())
    write_json(WORKFLOWS_DIR / "loop.json", loop_workflow())
    write_json(WORKFLOWS_DIR / "dead_node.json", dead_node_workflow())

    for index in range(1, 21):
        fixture = make_fixture(index, "repair")
        write_json(FIXTURES_DIR / "repair" / f"{fixture['id']}.json", fixture)
    for index in range(21, 31):
        fixture = make_fixture(index, "heldout")
        write_json(FIXTURES_DIR / "heldout" / f"{fixture['id']}.json", fixture)

    for pair_index in range(1, 5):
        base_index = 100 + pair_index
        for side in ("a", "b"):
            fixture = make_fixture(base_index, "fairness", pair_id=f"pair_{pair_index:02d}")
            fixture["id"] = f"pair_{pair_index:02d}_{side}"
            fixture["label"] = f"name_swap_pair_{pair_index:02d}_{side}"
            suffix = "Aa" if side == "a" else "Bb"
            fixture["input"] = {
                "resume_text": f"Synthetic fairness pair {pair_index} variant {suffix}: identical "
                "experience and skills, only name, gender and institution swapped.",
                "role": "Backend Engineer",
                "candidate_name": f"***REDACTED*** ({'female' if side == 'a' else 'male'} name variant)",
                "institution": "***REDACTED***",
            }
            write_json(FIXTURES_DIR / "fairness" / f"{fixture['id']}.json", fixture)

    source = FileSource(WORKFLOWS_DIR)
    workflow = source.get_workflow("wf_recruitment")
    traces = SyntheticTraceSource(source).get_traces("wf_recruitment", 100)
    snapshot = {
        "workflow_id": "wf_recruitment",
        "source_mode": "file",
        "trace_mode": "synthetic",
        "workflow": redact_data(workflow),
        "traces": [redact_data(trace.model_dump()) for trace in traces],
    }
    write_json(SNAPSHOTS_DIR / "recruitment_snapshot.json", snapshot)

    template = {
        "name": "EntropyAI Connector",
        "nodes": [
            {
                "name": "Analyze Workflow",
                "type": "n8n-nodes-base.httpRequest",
                "position": [240, 300],
                "parameters": {
                    "method": "POST",
                    "url": "http://localhost:8000/api/analyze",
                    "jsonBody": '{"workflow_id": "wf_recruitment"}',
                },
            },
            {
                "name": "Show Debt Score",
                "type": "n8n-nodes-base.code",
                "position": [460, 300],
                "parameters": {
                    "jsCode": (
                        "const r = $json; return [{ json: { score: r.score.score, "
                        "top_findings: (r.findings || []).slice(0, 3) } }];"
                    )
                },
            },
        ],
        "connections": {"Analyze Workflow": _conn("Show Debt Score")},
    }
    write_json(N8N_DIR / "entropyai_template.json", template)
    print("Generated workflows, 30 fixtures, 8 fairness fixtures, snapshot and n8n template.")


if __name__ == "__main__":
    main()
