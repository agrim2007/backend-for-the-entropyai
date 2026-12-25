# EntropyAI: Backend

EntropyAI is a "workflow doctor" for AI automation workflows in n8n: it pulls a workflow and its execution history, redacts secrets, builds a graph, detects process debt, scores it with a **Debt Score**, proposes a structural patch (`DEDUPE` / `CONSOLIDATE`), tests the patch by replaying recorded fixtures, repairs the patch when replay fails, checks a held-out set, requires **human approval**, and then writes the patch back safely (Mode A: new inactive copy; Mode B: in-place keeping the active flag).

This repository contains the **complete FastAPI backend**: adapters, redactor, graph/analyzer/score, patch engine, replay comparator, self-repair loop, validator suite, what-if sandbox, approval-gated Applier with backup/verify/rollback, audit log, approval report, optional read-only MCP server wrapper, sample data, fixtures and tests.

See [docs/project.md](docs/project.md), [docs/convention.md](docs/convention.md), [docs/techstack.md](docs/techstack.md) and [docs/checkpoint.md](docs/checkpoint.md).

---

## Quick start (offline demo: no network required)

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate     |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open http://127.0.0.1:8000/docs for the interactive API.

Default configuration is offline-safe: `SOURCE_MODE=file`, `TRACE_MODE=synthetic`, `REPLAY_MODE=mock`. Copy `.env.example` to `.env` to change modes.

Run the tests:

```bash
# from the repository root
pytest -q
# or: cd backend && pytest -q
```

Lint: `ruff check backend/app backend/tests backend/scripts` (from the repo root).

---

## Frontend (integrated, served by the same backend)

Open **http://127.0.0.1:8000/** after starting uvicorn — the FastAPI server serves the integrated React frontend (`frontend/index.html`) at the root, and every screen is backed by the live `/api` endpoints (no bundled demo data):

- **Dashboard** — workflows from the backend, real Debt Scores, run/review queue.
- **Scan workflow** — paste or upload an n8n JSON, preview redaction, then "Import to backend" (`POST /api/workflows/import`). Your workflow is stored locally under `data/workflows/uploaded/` (git-ignored).
- **Snapshot page** — redacted graph with finding flags, Debt Score with factor breakdown (R/F/C/L/M), waste signals list (select to highlight nodes), and "Create patch run" which executes the full backend repair pipeline (`POST /api/repair-runs`).
- **Run page** — attempt timeline with per-fixture baseline/candidate diffs (17/20 → 20/20), approval form (runs the validator + creates the PR + records approval), safe write-back steps (preflight → Mode A inactive copy → verify hash → rollback), audit logs, and report export (PDF built in the browser).
- **Loop workflows** display `OUT_OF_SCOPE` with the cycle highlighted and can't start a patch run.

If the backend URL changes, serve the page from the backend (same origin) or set an explicit base; by default it calls `/api` relative to the page. Start command is unchanged:

```bash
cd backend && uvicorn app.main:app --reload --port 8000
# app:  http://127.0.0.1:8000/     docs: http://127.0.0.1:8000/docs
```

---

## Demo flow (matches the scripted story)

1. `POST /api/connect` → mode badge info (`file` / `synthetic` / `mock`).
2. `GET /api/workflows` → `wf_recruitment`, `wf_loop`, `wf_dead_node`.
3. `POST /api/analyze {"workflow_id": "wf_recruitment"}`
   → 9 nodes, 5 LLM calls, Debt Score **48 (yellow)**, findings: `DUPLICATE_LLM` (Summary A/B identical in 45/45 runs), `MERGE_CANDIDATE` (Skills/Experience/Fit), `RETRY_HEAVY` (10%), 4 `HIDDEN_DEPENDENCY`.
4. `POST /api/sandbox/estimate {"analysis_id": ..., "action": "remove_node", "target_nodes": ["Summary B"]}`
   → 5 → 4 calls, ₹5,000 → ₹4,000/month, labeled **"Estimated, not tested"**.
5. `POST /api/repair-runs {"workflow_id": "wf_recruitment"}` → `run_id`, poll `GET /api/repair-runs/{run_id}`
   → Attempt 1 (2 LLM calls) fails 3 fixtures on Experience drift (9, 12, 15 points) → self-repair → Attempt 2 (3 calls) passes **20/20** repair and **10/10** held-out, fairness **4/4** within ±2, Debt Score **48 → 17**, calls 5 → 3, ₹5 → ₹3/run.
6. `POST /api/validator-runs` → the real `caught/10` (currently 10/10) for 10 deliberately bad patches.
7. `POST /api/pull-requests {"workflow_id": "wf_recruitment", "repair_run_id": ...}` → Workflow Pull Request.
8. `POST /api/pull-requests/{id}/approve {"approved_by": "you", "write_mode": "A"}` → `approval_id`. Approval is refused until replay passed and the validator has run.
9. `POST /api/apply {"approval_id": ..., "mode": "A"}` → creates `[EntropyAI v2] Recruitment Screening` as an inactive copy, verifies the canonical hash, writes audit entries. Applying without an approval returns `APPROVAL_REQUIRED`. Editing the workflow after analysis returns `STALE_WORKFLOW` and writes nothing.
10. `GET /api/report/{pr_id}` → one-page Approval Report (JSON + printable HTML).
11. `GET /api/audit` → append-only audit log (approve, apply, rollback, abort).

Other storylines:

- `POST /api/analyze {"workflow_id": "wf_loop"}` → HTTP 422 with `OUT_OF_SCOPE` (loops are unsupported).
- `POST /api/analyze {"workflow_id": "wf_dead_node"}` → `DEAD_NODE` flagged for `Manual Review Notification`; never auto-removed.

---

## API surface (base path `/api`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness |
| POST | `/connect` | test source connection, report modes |
| GET | `/workflows` | list workflows |
| POST | `/analyze` | `{workflow_id}` → graph, findings, score (or `OUT_OF_SCOPE`) |
| GET | `/analysis/{id}` | stored analysis |
| POST | `/patches/propose` | `{workflow_id \| analysis_id, strategy}` → patch + estimated score |
| POST | `/sandbox/estimate` | formula-only estimate ("Estimated, not tested") |
| POST | `/replay-runs` | start replay → `run_id` (poll `GET /replay-runs/{run_id}`) |
| POST | `/repair-runs` | start propose → replay → repair → held-out → fairness → `run_id` (poll `GET /repair-runs/{run_id}`) |
| POST | `/validator-runs` | run the 10 bad-patch suite → `caught/10` |
| GET | `/validator-runs/{run_id}` | stored validator run |
| POST | `/pull-requests` | build a PR from a passing repair run |
| GET | `/pull-requests`, `/pull-requests/{id}` | list / fetch PRs |
| POST | `/pull-requests/{id}/approve` | human approval → `approval_id` |
| POST | `/pull-requests/{id}/reject` | reject with reason |
| POST | `/apply` | `{approval_id, mode}` → Applier (Mode A or B) |
| GET | `/report/{pr_id}` | Approval Report data + printable HTML |
| GET | `/audit` | append-only audit log |

Errors use one shape: `{"error": {"code": "...", "message": "...", "details": {}}}` with codes `OUT_OF_SCOPE`, `STALE_WORKFLOW`, `APPROVAL_REQUIRED`, `VERIFICATION_MISMATCH`, `SOURCE_UNAVAILABLE`, `VALIDATION_ERROR`, `NOT_FOUND`.

---

## Architecture

```
backend/app/
  main.py              FastAPI app factory + error envelope
  config.py            env-driven Settings (no hardcoded URLs or keys)
  errors.py            typed exceptions mapped to API error codes
  models/              Pydantic contracts (core, patch, replay, pr, workflow)
  sources/             WorkflowSource: FileSource, RestSource, McpSource
  traces/              TraceSource: SyntheticTraceSource, RestTraceSource, McpTraceSource + n8n adapter
  redact/              Redactor (keys, bearer tokens, keys, emails, phone numbers)
  graph/               compile DAG, scope check, expression refs, hidden/dangling refs
  analyzer/            detectors (DUPLICATE_LLM, MERGE_CANDIDATE, RETRY_HEAVY, HIDDEN_DEPENDENCY, DEAD_NODE) + metrics
  score/               Debt Score with renormalization
  patches/             ops (remove_node, merge_llm_nodes, rewrite_refs), generator, estimator
  replay/              mock simulator, side-effect stubs, comparator, engine, fairness
  repair/              self-repair loop (max 3), rule-based + optional LLM repairer
  validator/           10 bad patches + safety checks + suite
  sandbox/             what-if estimator
  applier/             gated write-back: approval, fresh fetch, version check, backup, verify, rollback
  report/              Approval Report data + printable HTML
  mcp_server/          optional read-only MCP wrapper (analyze_workflow, propose_patch, run_replay)
  store.py / db.py     SQLite (SQLModel): analyses, patches, runs, PRs, approvals, audit, backups
  services.py          orchestration used by thin routers
  api/routers/         thin FastAPI routers
```

### Safety properties (enforced in code and tests)

- **Never write redacted JSON back**: patches are ops applied to a freshly fetched original in memory; a test asserts secrets survive the write path and no `***REDACTED***` marker enters it.
- **Never activate a workflow**: Mode A forces `active: false`; Mode B preserves the current `active` flag; Mode C is rejected.
- **Human approval gate**: `/apply` requires a recorded approval matching the PR's patch; approving requires passing replay and a completed validator run.
- **Stale workflow abort**: version marker (`versionId`/`updatedAt`) is checked at write time → `STALE_WORKFLOW`.
- **Verify-after-write + rollback**: canonical SHA-256 (server fields ignored) compared after re-fetch; mismatch rolls back and raises `VERIFICATION_MISMATCH`.
- **Held-out isolation**: repair prompts are built only from repair-set failures; a test asserts no held-out id or input ever appears in the repair prompt.
- **No real side effects in replay**: DB/email/HTTP nodes are stubbed and compared; fixtures pass only when score delta ≤ 5 (per score field), decision identical, schema valid, side effects identical, and no new errors.
- **Dead nodes flagged, never removed**; **cycles → `OUT_OF_SCOPE`**.
- **Honest wording**: estimates labeled "Estimated, not tested"; results reported as "Tested on N fixtures, no failures observed" with the rule-of-three confidence note; validator reports the real `caught/10`.

---

## Using your own n8n workflow (any acyclic workflow)

Fill in the root **`.env`** file with your keys (it is git-ignored; `config.py` loads it at startup):

- **Easiest (no keys):** export the workflow JSON from n8n (workflow menu -> Download) and save it as `data/workflows/my_workflow.json` with an `"id"`, `"name"` and `"versionId"`. Keep `SOURCE_MODE=file`, `TRACE_MODE=synthetic`, `REPLAY_MODE=mock`.
- **Live n8n:** set `SOURCE_MODE=rest`, `TRACE_MODE=rest`, `N8N_BASE_URL`, `N8N_API_KEY` (or `SOURCE_MODE=mcp`, `N8N_MCP_URL`, `N8N_MCP_TOKEN`). Executions pull real per-node outputs when n8n saves them.
- **Live LLM evaluation:** set `REPLAY_MODE=live`, `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` and add the provider host to `LLM_PROXY_ALLOWLIST`. Live mode actually re-runs merged prompts (temperature 0, 3 runs, variance reported) instead of assuming equivalence.

Then run the same endpoints with `"workflow_id"` = your workflow's id:

```bash
curl -X POST http://127.0.0.1:8000/api/analyze          -d '{"workflow_id":"my_workflow"}'
curl -X POST http://127.0.0.1:8000/api/patches/propose  -d '{"workflow_id":"my_workflow","strategy":"consolidate"}'
curl -X POST http://127.0.0.1:8000/api/repair-runs      -d '{"workflow_id":"my_workflow"}'
```

What is automatic for **any** workflow the backend has not seen:

- **Fixtures:** derived from the workflow's own executions (real traces when available, synthetic otherwise) and cached under `data/fixtures/auto/<workflow_id>/` with a deterministic 2/3 repair + 1/3 held-out hash split. No hand-written fixtures needed.
- **Replay:** generic simulator compares sink-node outputs, LLM node outputs (prompt changes shift scores), merged-member outputs, stubbed side effects and new errors using the same five pass criteria. In mock mode a merged LLM call is assumed equivalent to its parts (structure + side effects verified); switch to `REPLAY_MODE=live` to actually test the merged call.
- **Self-repair:** rule-based repairer un-merges the diverging node or steps back conservatively (max 3 attempts); optional LLM repairer when `LLM_*` is configured.
- **Validator:** mutations locate their targets dynamically (last side-effect node, first db write, first scoring LLM, etc.); cases that do not apply to a workflow are reported as not caught — the real `caught/10` is always reported as-is.
- **PR + Applier:** approval gate, stale-version abort, backup, verify-after-write, rollback work identically.

The demo recruitment workflow keeps its scripted fixtures and scripted drift story; the generic path is covered by `backend/tests/test_unseen_workflow.py` (a brand-new "Invoice Intake" workflow run end to end: analyze -> patch -> auto fixtures -> repair -> validator -> PR -> approve -> apply).

---

## Sources and modes

| Env var | Values | Notes |
|---|---|---|
| `SOURCE_MODE` | `file` (default), `rest`, `mcp` | `file` reads `data/workflows/*.json` and writes copies to `data/workflows/created/` |
| `TRACE_MODE` | `synthetic` (default), `rest`, `mcp` | falls back to synthetic traces when execution outputs are missing/unavailable |
| `REPLAY_MODE` | `mock` (default), `live` | live uses temperature 0 and an allowlisted LLM proxy |
| `N8N_BASE_URL`, `N8N_API_KEY` | rest mode | header `X-N8N-API-KEY` |
| `N8N_MCP_URL`, `N8N_MCP_TOKEN` | mcp mode | streamable HTTP; tool names overridable via `N8N_MCP_TOOL_LIST`, `N8N_MCP_TOOL_GET`, `N8N_MCP_TOOL_CREATE`, `N8N_MCP_TOOL_UPDATE`, `N8N_MCP_TOOL_LIST_EXECUTIONS`, `N8N_MCP_TOOL_GET_EXECUTION` |
| `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_PROXY_ALLOWLIST` | optional | used by LLM repair and live replay; rule-based repairer is the default |
| `WRITE_MODE_DEFAULT` | `A`, `B` | `C` is disabled |
| `DATABASE_URL` | `sqlite:///./entropyai.db` | append-only audit, redacted run data |
| `TARGET_COST_INR`, `TARGET_LATENCY_S` | `3`, `8` | leave empty to exclude a factor (weights renormalize) |
| `PRICE_PER_LLM_CALL_INR` | `1` | demo cost assumption |

n8n MCP tool names and REST field names are unverified assumptions from the spec (`[VERIFY]` in `docs/techstack.md`); they are mapped inside `sources/` and `traces/` adapters only.

---

## Optional read-only MCP server

`python -m app.mcp_server.server` exposes `analyze_workflow`, `propose_patch` and `run_replay`. It has **no** approve, apply, reject or rollback tools.

---

## Data and tests

- `data/workflows/`: 3 synthetic n8n workflows (`recruitment.json` 9 nodes / 5 LLM calls, `loop.json`, `dead_node.json`).
- `data/fixtures/`: 20 repair + 10 held-out fixtures + 4 fairness swap pairs, each labeled `source: synthetic`.
- `data/snapshots/recruitment_snapshot.json`: cached redacted workflow + traces for fully offline analysis.
- `n8n/entropyai_template.json`: bonus connector template calling `/api/analyze`.
- `backend/scripts/generate_data.py`: regenerates all sample data deterministically.
- `backend/tests/`: 67 tests covering score formula, cycle detection, ops + dangling check, comparator criteria, held-out isolation, repair loop repeatability, validator suite, applier (stale / rollback / never activates), redaction, sources, and the full API demo flow.

## Known limits (honest)

- Passing replay is evidence, not proof; equivalence of LLM outputs is sampled, not proven.
- Debt Score weights and thresholds are heuristic defaults.
- Mock-mode drift behavior is scripted; live mode is needed for real model behavior.
- Loops are unsupported; dead nodes are flagged only.
- MCP/REST adapters are implemented against the documented shapes but must be verified against a real n8n instance (checkpoint T1–T8).
- The frontend, PDF renderer (browser print stylesheet HTML is provided) and n8n custom node are out of scope for this backend.
