# EntropyAI: techstack.md

> Tools, libraries, APIs, data models and run instructions.
> Versions marked `[VERIFY]` must be checked when setting up. Do not assume they are correct.

---

## 1. Stack at a glance

| Layer | Choice | Why |
|---|---|---|
| Frontend | React + TypeScript | Typed, fast to build |
| Graph UI | React Flow | 2D node graph, animations |
| Charts | Recharts | Score meter and bars |
| Backend | Python 3.11+, FastAPI | Quick API, Pydantic native |
| Models | Pydantic v2 | Contracts between modules |
| Graph logic | NetworkX | DAG check, paths, groups |
| MCP client | Python `mcp` SDK (streamable HTTP) [VERIFY] | Talk to n8n MCP |
| HTTP | `httpx` | REST fallback, async |
| DB | SQLite (demo), PostgreSQL (optional) | Runs, audit log, fixtures index |
| ORM | SQLModel or SQLAlchemy | Simple persistence |
| LLM | Any provider via a thin client (`LLM_PROVIDER`) | Repair and live replay |
| Tests | pytest | Backend tests |
| Lint/format | ruff (Python), eslint + prettier (TS) | Consistency |
| PDF/report | Browser print stylesheet (primary), WeasyPrint optional | One-page report |

## 2. Integration with n8n

### 2.1 Primary: MCP
- n8n instance exposes workflows/executions through an MCP server (the built-in MCP Server Trigger node or a community MCP server) [VERIFY].
- EntropyAI backend acts as an **MCP client** and calls tools for: list workflows, get workflow, list/get executions, create workflow, update workflow.
- Exact tool names depend on the server used. Record them in `checkpoint.md` (T1-T4) and map them inside `McpSource` / `McpTraceSource` only.

### 2.2 Fallback: n8n REST API [VERIFY]
- Public API endpoints for workflows and executions with an API key header.
- Implemented in `RestSource` / `RestTraceSource`.

### 2.3 Demo fallback: files
- `FileSource` reads `data/workflows/*.json`.
- `SyntheticTraceSource` generates executions with controlled duplicate and drift behavior.
- `data/snapshots/` stores cached live responses (redacted) for fully offline demo.

### 2.4 Optional bonus
- **Read-only MCP server** exposing `analyze_workflow`, `propose_patch`, `run_replay`. No approve/apply tools.
- **n8n connector**: `n8n/entropyai_template.json`, a template workflow with HTTP Request nodes calling EntropyAI's `/api/analyze`. A custom node only if time remains.

## 3. Backend modules

| Module | Responsibility |
|---|---|
| `sources` | Fetch/write workflows (MCP, REST, File) |
| `traces` | Fetch executions (MCP, REST, Synthetic) |
| `redact` | Produce analysis-only redacted copies |
| `graph` | Build DAG from nodes/connections; cycle check; expression-ref extraction |
| `analyzer` | Detect findings with evidence |
| `score` | Compute Debt Score and factor breakdown |
| `patches` | Generate patch ops; apply ops to JSON in memory; dangling check |
| `replay` | Mock/Live replay, comparator, side-effect stubs |
| `repair` | LLM repair loop, repair/held-out split enforcement |
| `validator` | 10 bad-patch suite |
| `sandbox` | Formula-based what-if estimate |
| `applier` | Safe write-back (Mode A/B), version check, backup, verify, rollback |
| `report` | Approval report data |
| `mcp_server` | Optional read-only MCP wrapper |
| `api` | Thin FastAPI routers |

## 4. Core algorithms (reference)

### 4.1 Graph build and scope check
```python
import networkx as nx

def build_graph(workflow: dict) -> nx.DiGraph:
    g = nx.DiGraph()
    for n in workflow["nodes"]:
        g.add_node(n["name"], type=n["type"], params=n.get("parameters", {}))
    for src, outputs in workflow["connections"].items():
        for branch in outputs.get("main", []):
            for edge in branch or []:
                g.add_edge(src, edge["node"])
    return g

def in_scope(g: nx.DiGraph) -> bool:
    return nx.is_directed_acyclic_graph(g)   # False -> OUT_OF_SCOPE
```
(n8n JSON shape `nodes` / `connections` [VERIFY] against a real export.)

### 4.2 Debt Score
```python
WEIGHTS = {"R": 0.30, "F": 0.25, "C": 0.20, "L": 0.15, "M": 0.10}

def debt_score(factors: dict[str, float | None]) -> float:
    active = {k: v for k, v in factors.items() if v is not None}
    total_w = sum(WEIGHTS[k] for k in active)
    return round(100 * sum(WEIGHTS[k] * v for k, v in active.items()) / total_w, 1)
```
Factors set to `None` (unset target) are excluded and weights renormalized.

### 4.3 Duplicate detection
Two LLM nodes are a duplicate group if (a) normalized prompt/task similarity is above threshold and (b) their recorded outputs are identical across all shared executions (evidence: `45/45`).
Merge candidates: LLM nodes with the same inputs, independent outputs, and compatible schemas.

### 4.4 Replay comparator
For each fixture, compare old recorded result vs new result:
```
pass = |score_new - score_old| <= 5
   and decision_new == decision_old
   and schema_valid(new)
   and stubbed_side_effects_new == stubbed_side_effects_old
   and no_new_errors(new)
```

### 4.5 Repair loop
```
for attempt in 1..3:
    result = replay(patch, repair_set)
    if all pass: break
    patch = llm_revise(patch, failures_from_repair_set_only)
final = replay(patch, held_out_set)   # no failure details fed back
```

### 4.6 Applier hash verification
Canonicalize JSON (sorted keys, drop server fields such as `id`, `createdAt`, `updatedAt`, `versionId`) [VERIFY field names], hash with SHA-256, compare expected vs re-fetched.

## 5. Data models (Pydantic, summary)

```python
class Finding(BaseModel):
    id: str
    type: Literal["DUPLICATE_LLM","MERGE_CANDIDATE","RETRY_HEAVY","HIDDEN_DEPENDENCY","DEAD_NODE"]
    nodes: list[str]
    evidence: dict          # e.g. {"identical_runs": 45, "total_runs": 45}
    explanation: str        # shown in Why? Card

class PatchOp(BaseModel):
    op: Literal["remove_node","merge_llm_nodes","rewrite_refs"]
    node: str | None = None
    nodes: list[str] | None = None
    new_name: str | None = None
    redirect_to: str | None = None
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None

class Patch(BaseModel):
    patch_id: str
    type: Literal["DEDUPE","CONSOLIDATE"]
    base_version: str
    ops: list[PatchOp]

class Fixture(BaseModel):
    id: str
    split: Literal["repair","heldout"]
    source: Literal["real","synthetic"]
    input: dict
    old_output: dict
    old_side_effects: list[dict]

class FixtureResult(BaseModel):
    fixture_id: str
    passed: bool
    score_delta: float | None
    reasons: list[str]      # which criteria failed

class RepairAttempt(BaseModel):
    attempt: int
    patch: Patch
    repair_passed: int
    repair_total: int

class ScoreBreakdown(BaseModel):
    R: float | None; F: float | None; C: float | None; L: float | None; M: float | None
    score: float
    band: Literal["green","yellow","red"]

class PullRequest(BaseModel):
    pr_id: str
    workflow_id: str
    patch: Patch
    score_before: ScoreBreakdown
    score_after: ScoreBreakdown
    replay_summary: dict
    heldout_summary: dict
    validator_caught: int
    validator_total: int
    status: str

class AuditEntry(BaseModel):
    id: str; time: str; actor: str; action: str
    workflow_id: str; patch_id: str | None
    before_hash: str | None; after_hash: str | None; result: str
```

## 6. API surface (all under `/api`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/connect` | Test source connection, report mode (mcp/rest/file) |
| GET | `/workflows` | List workflows |
| POST | `/analyze` | `{workflow_id}` -> graph, findings, score (or `OUT_OF_SCOPE`) |
| GET | `/analysis/{id}` | Fetch stored analysis |
| POST | `/patches/propose` | Generate patch from findings |
| POST | `/sandbox/estimate` | Formula-only estimate (labeled not tested) |
| POST | `/replay-runs` | Start replay -> `run_id` |
| GET | `/replay-runs/{run_id}` | Progress/results |
| POST | `/repair-runs` | Start repair loop -> `run_id` |
| POST | `/validator-runs` | Run 10 bad-patch suite |
| POST | `/pull-requests` | Build PR from passed patch |
| POST | `/pull-requests/{id}/approve` | Human approval -> `approval_id` |
| POST | `/pull-requests/{id}/reject` | Reject |
| POST | `/apply` | `{approval_id, mode}` -> Applier |
| GET | `/report/{pr_id}` | Approval report data |
| GET | `/audit` | Audit log |

## 7. Database tables (SQLite demo)

`analyses`, `findings`, `patches`, `replay_runs`, `fixture_results`, `repair_attempts`, `validator_runs`, `pull_requests`, `approvals`, `audit_log`, `snapshots`.
Store redacted data only, except the Applier's in-memory fetch which is never persisted unredacted. Backups of originals go to an access-restricted local folder and are excluded from git.

## 8. Frontend pages and components

Pages: `Connect`, `Dashboard` (graph + score), `Analysis`, `PullRequest`, `Report`.
Components: `WorkflowGraph` (React Flow), `ScoreMeter`, `WhyCard`, `FindingList`, `SandboxPanel`, `ReplayProgress`, `RepairTimeline`, `ValidatorGrid`, `DiffView`, `ApprovalBar`, `ReportPage`, `ModeBadge` (shows MCP/REST/File + Mock/Live).

## 9. Environment variables (`.env.example`)

```
SOURCE_MODE=file            # mcp | rest | file
TRACE_MODE=synthetic        # mcp | rest | synthetic
N8N_BASE_URL=
N8N_API_KEY=
N8N_MCP_URL=
N8N_MCP_TOKEN=
REPLAY_MODE=mock            # mock | live
LLM_PROVIDER=
LLM_API_KEY=
LLM_MODEL=
LLM_PROXY_ALLOWLIST=
WRITE_MODE_DEFAULT=A        # A | B (C disabled)
DATABASE_URL=sqlite:///./entropyai.db
TARGET_COST_INR=3
TARGET_LATENCY_S=8
```

## 10. Run instructions (target)

```
# backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# frontend
cd frontend
npm install
npm run dev            # http://localhost:5173

# tests
cd backend && pytest -q
```

Offline demo: set `SOURCE_MODE=file`, `TRACE_MODE=synthetic`, `REPLAY_MODE=mock`. Nothing else is required.

## 11. Suggested dependencies

Backend: `fastapi`, `uvicorn`, `pydantic`, `networkx`, `httpx`, `mcp`, `sqlmodel`, `pytest`, `ruff`, `python-dotenv`.
Frontend: `react`, `typescript`, `vite`, `reactflow` (or `@xyflow/react`), `recharts`, `axios` or `fetch` wrapper, `eslint`, `prettier`.
(Exact package names/versions: [VERIFY] at install time.)

## 12. Assumptions that must be verified (see checkpoint T1-T8)

- n8n MCP/REST can return full workflow JSON with `nodes` and `connections`.
- Executions include per-node input/output data.
- A new inactive workflow can be created, and an API key can be restricted to read+create(+update).
- Secrets appear in workflow JSON (so redaction is needed).
- An n8n HTTP Request node can reach our FastAPI.
- The n8n version/plan supports the needed features.