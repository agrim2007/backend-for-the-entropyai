# EntropyAI: checkpoint.md

> Living progress file. Update after every block. Checked boxes = done and tested.
> This copy reflects the backend build shipped in this repository.

---

## 1. Feasibility tests (hours 0-2)

| # | Test | Result | Notes / tool names | If FAIL -> |
|---|---|---|---|---|
| T1 | List workflows via MCP | NOT RUN | Offline demo uses `FileSource`; MCP adapter implemented against streamable HTTP | Use REST; else FileSource |
| T2 | get_workflow returns full `nodes` + `connections` | NOT RUN | FileSource + REST adapter implemented | Use REST export; else FileSource |
| T3 | Executions return per-node input/output data | NOT RUN | Synthetic traces used offline; REST/MCP trace adapters implemented | SyntheticTraceSource |
| T4 | Create an inactive workflow | NOT RUN (live) | FileSource create works and is covered by tests | REST `POST /workflows` |
| T5 | API key can be limited to read + create (+ update) | NOT RUN | Mode C disabled in code | Throwaway n8n instance |
| T6 | Secrets appear in workflow JSON | PARTIAL | Redactor handles keys, bearer tokens, key-like strings, emails, phones; unit-tested | Keep redaction |
| T7 | n8n HTTP Request node can call our FastAPI | NOT RUN | `n8n/entropyai_template.json` provided | Skip connector bonus |
| T8 | n8n version/plan supports needed features | NOT RUN | Adapters map field names defensively | Adjust adapters |

**Gate 0 decision:** FileSource + SyntheticTraceSource selected for the offline demo; RestSource / McpSource / RestTraceSource / McpTraceSource are implemented behind the same interfaces and need verification against a real n8n instance (T1-T8).

## 2. Phase plan

### Phase 1: Foundation
- [x] Repo skeleton created per `convention.md` (`backend/app/...`, `data/...`, `docs/...`, `n8n/...`)
- [x] `.env.example` and `config.py`
- [x] Pydantic models for Finding, Patch, Fixture, ScoreBreakdown, PullRequest, AuditEntry
- [x] `WorkflowSource` interface + `FileSource`
- [x] `RestSource` and `McpSource` (untested against live n8n)
- [x] `TraceSource` interface + `SyntheticTraceSource` (+ REST/MCP adapters + n8n execution adapter)
- [x] Redactor + test that redacted markers cannot reach the write path
- [x] Recruitment workflow (9 nodes, 5 LLM calls) + loop workflow + dead-node workflow
- [x] Cached snapshot (`data/snapshots/recruitment_snapshot.json`) works fully offline

**Gate 1:** PASS — `POST /api/analyze` loads the recruitment workflow from file and returns 9 nodes / 9 edges.

### Phase 2: Analysis and score
- [x] Graph builder + DAG check (loop -> `OUT_OF_SCOPE`)
- [x] Expression-reference extraction (for M)
- [x] Detectors: DUPLICATE_LLM, MERGE_CANDIDATE, RETRY_HEAVY, HIDDEN_DEPENDENCY, DEAD_NODE
- [x] Evidence strings (e.g. identical outputs 45/45)
- [x] Debt Score with renormalization
- [x] Test: recruitment workflow before = 48
- [x] Test: loop workflow -> `OUT_OF_SCOPE`

**Gate 2:** PASS — Score 48 reproducible; findings match the demo story.

### Phase 3: Patch engine
- [x] Ops: `remove_node`, `rewrite_refs`, `merge_llm_nodes`
- [x] Apply ops to JSON in memory
- [x] Dangling-reference check
- [x] DEDUPE patch for Summary A/B
- [x] CONSOLIDATE patch (attempt 1: 2 calls; attempt 2: 3 calls)
- [x] Test: score after = 17 for final patch

**Gate 3:** PASS — Patch applies cleanly and graph after-state is valid.

### Phase 4: Replay
- [x] Fixture set: 20 repair + 10 held-out, each labeled `source: synthetic`
- [x] 4 name-swap fairness pairs
- [x] Side-effect stubs and comparator
- [x] Comparator tests for each of the 5 pass criteria
- [x] Mock mode end-to-end
- [x] Live mode path (allowlisted proxy, temperature 0, 3 runs, variance reported) — implemented, not run against a live provider
- [x] Attempt 1 fails 3 fixtures on Experience (drift 9, 12, 15 points)

**Gate 4:** PASS — Replay produces per-fixture pass/fail with reasons, offline.

### Phase 5: Self-repair
- [x] Repair loop, max 3 attempts
- [x] Repair prompt uses repair-set failures only
- [x] Test: held-out data absent from repair prompt
- [x] Attempt 2 passes 20/20 repair and 10/10 held-out
- [x] Failed repair ends in `FAILED` with reason, not silent success

**Gate 5:** PASS — Demo story runs reliably 3 times in a row (tested).

### Phase 6: Validator
- [x] 10 bad patches implemented
- [x] Each run through replay + safety checks
- [x] Real `caught/10` recorded honestly (currently 10/10)
- [x] "Save Record removed" case rejected for side-effect mismatch, not repaired

**Gate 6:** PASS — Validator result displayed with the true number.

### Phase 7: UI core
- [ ] Frontend not built (backend-only request); API returns graph nodes with debt colors, findings with Why? card fields, score breakdown, replay/repair progress, validator grid.

### Phase 8: Workflow Pull Request
- [x] Backend PR model: before/after scores, replay + held-out + fairness + validator evidence, repair attempts, risks
- [x] Approve / Reject endpoints; approval refused until replay PASSED + validator run
- [x] Backend rejects apply without approval (`APPROVAL_REQUIRED`) — tested

**Gate 8:** PASS (backend).

### Phase 9: Applier
- [x] Fresh fetch
- [x] Version check, abort if changed (`STALE_WORKFLOW`)
- [x] Backup (file in `data/originals/`, git-ignored; record in DB)
- [x] Apply ops to original JSON, never to redacted copy
- [x] Write Mode A (inactive copy `[EntropyAI v2] <name>`)
- [x] Re-fetch + canonical hash verify; rollback on mismatch
- [x] Audit log entry
- [x] Test: never sets `active: true`
- [x] Test: stale workflow aborts
- [x] Mode B (in-place, keeps active flag)

**Gate 9:** PASS offline (FileSource); live n8n demo pending a throwaway instance.

### Phase 10: Extras
- [x] What-If Sandbox (remove Summary B: 5 -> 4 calls, 48 -> 39, INR 5,000 -> 4,000, "Estimated, not tested")
- [x] One-page Approval Report (printable HTML + JSON data)
- [x] Read-only MCP server wrapper (`analyze_workflow`, `propose_patch`, `run_replay`; no approve/apply)
- [x] n8n connector template (`n8n/entropyai_template.json`)
- [ ] Graph animations (frontend)

### Phase 11: Polish and rehearsal
- [x] Offline demo mode tested with zero network (pytest, file + synthetic + mock)
- [x] README with run steps
- [x] Honest wording in report/API labels
- [ ] Browser screen recording and pitch slides (frontend/demo work)

## 3. Metrics recorded (offline demo, synthetic data)

| Metric | Value |
|---|---|
| Debt Score before / after | 48 / 17 |
| LLM calls before / after | 5 / 3 |
| Cost per run before / after | INR 5 / INR 3 |
| Repair set pass | 17/20 attempt 1, 20/20 attempt 2 |
| Held-out pass | 10/10 |
| Fairness pairs within +/-2 | 4/4 |
| Validator caught | 10/10 |
| Replay mode used | Mock |
| Source mode used | File |
| Fixtures real / synthetic count | 0 / 30 (+8 fairness) |

## 9. Decisions log

| Date/Hour | Decision | Reason | Impact |
|---|---|---|---|
| 2026-12-25 | FileSource + SyntheticTraceSource for offline demo; REST/MCP adapters implemented behind interfaces | No live n8n instance available and feasibility tests T1-T8 not run | Demo works fully offline; live adapters need verification |
| 2026-12-25 | Score comparison applies the +/-5 tolerance to final_score and each component score | Attempt 1 must fail 3 fixtures on Experience drift of 9-15 points | 17/20 attempt 1, 20/20 attempt 2 |
| 2026-12-25 | Validator safety checks run alongside replay | Tests the tester on schema validation / retries / side-effect rules | 10/10 caught, reported as-is |
| 2026-12-25 | Backend-only build (frontend not included) | Request was "build me complete backend" | UI pages remain future work |
