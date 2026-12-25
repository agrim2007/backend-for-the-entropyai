# EntropyAI: convention.md

> Rules every contributor (human or AI agent) must follow. Short, strict, enforceable.
> If a rule blocks you, note it in `checkpoint.md` under "Decisions" and keep going. Do not silently break it.

---

## 1. Golden rules (never break)

1. **Never write redacted JSON back to n8n.** Patches are ops applied to freshly fetched original JSON in memory.
2. **Never activate a workflow.** No code path may set `active: true` on a workflow it writes.
3. **No approve/apply in the MCP server wrapper.** It is read-only.
4. **Held-out fixtures never reach the repair step.** Not their inputs-vs-output diffs, not error text, not summaries.
5. **No real side effects in replay.** DB, email, HTTP are stubbed and compared.
6. **No secrets in logs, prompts, fixtures, commits, or the report.**
7. **Honest wording.** No "proves", "guaranteed", "100% safe", "nobody does this", no novelty scores.
8. **Human approval gate** must be enforced in the backend, not only the UI.
9. **Dead nodes are flagged, never auto-removed.**
10. **Cyclic workflows return `OUT_OF_SCOPE`.** Do not try to handle loops.

## 2. Repository layout

```
entropyai/
  backend/
    app/
      main.py
      config.py
      models/          # Pydantic models (shared contracts)
      sources/         # WorkflowSource: mcp_source.py, rest_source.py, file_source.py
      traces/          # TraceSource: mcp_trace.py, rest_trace.py, synthetic_trace.py
      redact/
      graph/
      analyzer/
      score/
      patches/
      replay/
      repair/
      validator/
      sandbox/
      applier/
      report/
      mcp_server/      # optional, read-only
      api/             # FastAPI routers only (thin)
    tests/
  frontend/
    src/
      components/
      pages/
      api/             # typed API client
      store/
      types/
  data/
    workflows/         # sample workflow JSON (redacted)
    fixtures/          # repair/ and heldout/ subfolders
    snapshots/         # cached n8n responses for offline demo
  n8n/
    entropyai_template.json
  docs/
    project.md convention.md techstack.md checkpoint.md
```

Rule: **API routers are thin.** Logic lives in the domain module (`score/`, `replay/`, etc.). Routers only validate, call, and return.

## 3. Naming

| Thing | Style | Example |
|---|---|---|
| Python files, modules, functions, variables | `snake_case` | `compute_debt_score` |
| Python classes, Pydantic models | `PascalCase` | `ReplayResult` |
| Constants, env vars | `UPPER_SNAKE` | `REPLAY_MODE` |
| TS/React components | `PascalCase` | `WhyCard.tsx` |
| TS variables, functions | `camelCase` | `fetchAnalysis` |
| TS types/interfaces | `PascalCase` | `PatchOp` |
| JSON fields in our API | `snake_case` | `base_version` |
| REST paths | kebab or lowercase plural | `/api/replay-runs` |
| Branches | `type/short-desc` | `feat/replay-comparator` |
| Fixture files | `fx_<nnn>_<tag>.json` | `fx_007_name_swap.json` |

Finding type enums (exact strings): `DUPLICATE_LLM`, `MERGE_CANDIDATE`, `RETRY_HEAVY`, `HIDDEN_DEPENDENCY`, `DEAD_NODE`.
Patch types: `DEDUPE`, `CONSOLIDATE`.
Op types: `remove_node`, `merge_llm_nodes`, `rewrite_refs`.
Status enums: `OUT_OF_SCOPE`, `PROPOSED`, `REPLAYING`, `FAILED`, `PASSED`, `APPROVED`, `REJECTED`, `APPLIED`, `ROLLED_BACK`, `ABORTED_STALE`.

## 4. Python conventions

- Python 3.11+ [VERIFY]. Type hints on every function signature.
- Format with `ruff format`; lint with `ruff check`. Line length 100.
- Pydantic models for every request, response and cross-module data. No raw dicts across module boundaries.
- Pure functions for scoring, graph analysis, ops application. They must be deterministic and unit-testable without network.
- Network and LLM calls live only in `sources/`, `traces/`, `replay/` (live mode) and `repair/`. Wrap them behind interfaces so tests can mock them.
- Errors: raise typed exceptions (`StaleWorkflowError`, `OutOfScopeError`, `ApprovalRequiredError`, `VerificationMismatchError`). Routers map them to HTTP codes.
- No bare `except:`. No silent `pass`.
- Every public function has a one-line docstring stating the contract.
- Time: use UTC ISO-8601 strings.

### Adapter interfaces

```python
class WorkflowSource(Protocol):
    def list_workflows(self) -> list[WorkflowMeta]: ...
    def get_workflow(self, workflow_id: str) -> dict: ...        # original, unredacted
    def create_workflow(self, body: dict) -> str: ...            # returns new id (inactive)
    def update_workflow(self, workflow_id: str, body: dict) -> None: ...

class TraceSource(Protocol):
    def list_executions(self, workflow_id: str, limit: int) -> list[ExecutionMeta]: ...
    def get_execution(self, execution_id: str) -> ExecutionDetail: ...
```

Implementations: `McpSource`, `RestSource`, `FileSource`; `McpTraceSource`, `RestTraceSource`, `SyntheticTraceSource`. Selected by env (`SOURCE_MODE`, `TRACE_MODE`). The app must run fully with `FileSource` + `SyntheticTraceSource` and zero network.

## 5. Frontend conventions

- React + TypeScript, `strict: true`. No `any` without a comment explaining why.
- One component per file. Props typed with an interface.
- Server state through a typed API client in `src/api/`; no ad-hoc `fetch` in components.
- Graph: React Flow, 2D only. Node colors: green/yellow/red follow Debt Score bands; removed nodes fade; merged nodes animate together.
- Every estimate shows a visible label: **"Estimated, not tested"**.
- Every test result shows its sample size: **"Tested on N fixtures, no failures observed"** (or the real failure count).
- Approve button is disabled until replay status is `PASSED` and validator has been run.
- Print stylesheet for the Approval Report (one page).

## 6. API conventions

- Base path `/api`. JSON in, JSON out.
- Success: `200/201` with a Pydantic response model.
- Errors use one shape:

```json
{ "error": { "code": "STALE_WORKFLOW", "message": "Workflow changed since analysis", "details": {} } }
```

- Codes: `OUT_OF_SCOPE`, `STALE_WORKFLOW`, `APPROVAL_REQUIRED`, `VERIFICATION_MISMATCH`, `SOURCE_UNAVAILABLE`, `VALIDATION_ERROR`.
- Long-running jobs (replay, repair) return a `run_id` immediately; progress via polling or SSE.
- Idempotent reads. Writes (`/apply`) require an `approval_id`.

## 7. Redaction

- Redact before anything is stored, logged, sent to an LLM, or shown in the UI.
- Redact keys matching (case-insensitive): `password`, `secret`, `token`, `apiKey`, `api_key`, `authorization`, `credentials`, and values that look like keys.
- Replacement string: `***REDACTED***`.
- Redacted copies are **analysis-only**. The Applier must fetch the original again.
- Test: a unit test must fail if any redacted marker can reach the write path.

## 8. Testing

- `pytest` for backend. Minimum tests before demo:
  - score formula (including renormalization when targets unset)
  - graph cycle detection -> `OUT_OF_SCOPE`
  - ops application and dangling-reference check
  - replay comparator (each of the 5 pass criteria, one failing test each)
  - held-out isolation (assert held-out data absent from repair prompt)
  - applier: stale version aborts; hash mismatch rolls back; never sets `active: true`
  - validator suite: all 10 bad patches executed; result recorded as-is
- Replay tests must run in Mock mode with no network.
- Fixtures are versioned in `data/fixtures/` with a `source: real|synthetic` field.
- A failing validator case is **reported, not hidden**.

## 9. Git and commits

- Small commits. Format: `type(scope): message`
  - types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`
  - example: `feat(replay): add side-effect stub comparator`
- Branch per feature; merge to `main` only when tests pass.
- Never commit `.env`, API keys, real customer data, or unredacted workflow JSON.
- Keep `data/snapshots/` redacted.

## 10. Config and environment

- All config via env vars loaded in `config.py`. No hardcoded URLs or keys.
- Provide `.env.example` with every variable and a placeholder.
- Variables listed in `techstack.md` section 9.

## 11. Logging and audit

- Structured logs (JSON), levels INFO/WARN/ERROR. Never log secrets or full prompts containing user PII.
- **Audit log** is separate and append-only: every approve, apply, rollback and abort writes `{id, time, actor, action, workflow_id, patch_id, before_hash, after_hash, result}`.

## 12. LLM usage rules

- Temperature 0 for replay and repair.
- Live replay: 3 runs per fixture, allowlisted proxy only.
- Prompts include only redacted data.
- Repair prompt includes: current patch, failing fixture diffs from the **repair set only**, constraints (allowed op types).
- Always validate LLM output against a Pydantic schema; reject and retry on invalid.
- Max 3 repair attempts; then mark `FAILED` and show the reason.

## 13. UI/report wording cheat sheet

| Use | Never use |
|---|---|
| Tested on 30 fixtures, no failures observed | 100% safe, proven safe |
| Estimated, not tested | Guaranteed savings |
| Sampled equivalence | Proven equivalence |
| Flagged for review | Auto-cleaned |
| Validator caught 10/10 (or the real number) | Perfect validator |
| Reduces cost in these fixtures | Always reduces cost |

## 14. Definition of done (per feature)

- Code merged, typed, linted.
- Unit test exists and passes.
- Works with offline cached data.
- Visible in the UI where relevant.
- Honest label/wording applied.
- Checked off in `checkpoint.md`.