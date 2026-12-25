# EntropyAI: project.md

> Version 3.0 | Hackathon build (36 hours) | Platform: n8n only
> Read this file first. It explains WHAT we build, WHY, and HOW it works.
> Companion files: `convention.md` (rules), `techstack.md` (tools, APIs, data models), `checkpoint.md` (plan and progress).
> `[VERIFY]` means the claim comes from memory and is not tested yet. Treat it as an assumption.

---

## 1. One-line summary

EntropyAI is a "workflow doctor" for AI automation workflows built in n8n. It pulls a workflow and its real execution history, finds waste (duplicate or mergeable LLM calls, retries, hidden dependencies), scores it with a **Debt Score**, proposes a patch, **tests the patch by replaying past executions**, repairs the patch if tests fail, asks a **human to approve**, and then writes the patch back to n8n safely.

Slide line:
> Like refactoring and testing for code, EntropyAI is cleanup, evidence and human approval for AI workflows.

## 2. Problem

AI workflows grow messy over time:
- The same LLM task runs twice in different branches.
- Several small LLM prompts could be one call.
- Retries pile up and hide unstable steps.
- Nodes reference distant nodes through expressions (hidden dependencies).

Result: higher cost, higher latency, lower reliability. Teams are afraid to clean up because they cannot tell whether the cleaner version behaves the same.

EntropyAI makes cleanup **measurable, tested and human-approved**.

## 3. Scope (strict)

| In scope | Out of scope |
|---|---|
| n8n workflows only | Zapier, Make, LangGraph, custom agents |
| Acyclic workflows only | Workflows with loops (returns `OUT_OF_SCOPE`) |
| Patch type DEDUPE | Auto-removing dead nodes |
| Patch type CONSOLIDATE | Auto-activating workflows |
| Human approval before any write | Fully autonomous apply |
| Mock and Live replay | Replaying real side effects |
| Write Mode A (default) and B | Write Mode C (roadmap only, off by default) |

Other rules:
- Dead or never-executed nodes are **flagged for human review only**.
- EntropyAI **never activates** a workflow.
- A full in-editor n8n extension is **not** built. n8n has no official custom editor panel [VERIFY], NetworkX is not available in n8n Code nodes, and 36 hours is too short. A thin connector (template workflow of HTTP Request nodes calling our FastAPI) is a bonus only.

## 4. End-to-end flow

```
Connect (MCP)
  -> Fetch workflow + executions
  -> Redact secrets
  -> Build graph
  -> Detect debt
  -> Score (Debt Score)
  -> Propose patch
  -> Replay old vs new
  -> Repair if failed (max 3 attempts)
  -> Human approval (Workflow Pull Request)
  -> Write back (Mode A/B)
  -> Verify (re-fetch + hash)
  -> Report (one-page PDF)
```

## 5. Architecture in one picture

```
 n8n instance
    |  (MCP server / REST API)           <- transport only, NOT the brain
    v
 WorkflowSource / TraceSource adapters
    |
    v
 EntropyAI FastAPI backend  (graph, detect, score, patch, replay, repair, validator, sandbox, applier, report)
    |
    v
 React + React Flow UI  (Why? card, graph animation, score meter, PR, report)
    |
    v  (only after human approval)
 Applier -> writes patch back to n8n via MCP/REST
```

Key idea: **MCP is only the pipe.** All intelligence lives in our own backend.

Optional bonus: EntropyAI exposed as a **read-only MCP server** with tools `analyze_workflow`, `propose_patch`, `run_replay`. It has deliberately **no approve or apply tool**, so an AI agent can never approve or apply a change.

## 6. Core concepts

### 6.1 Debt detection
Findings types:
- `DUPLICATE_LLM`: two LLM nodes with the same task and identical outputs across runs (example: 45/45).
- `MERGE_CANDIDATE`: several LLM nodes that could be one call.
- `RETRY_HEAVY`: high retry rate in executions.
- `HIDDEN_DEPENDENCY`: expression references to non-adjacent nodes.
- `DEAD_NODE`: never executed in the sampled history (review only).

Each finding carries evidence (node names, execution ids, counts) so the **Why? Card** can explain it.

### 6.2 Debt Score

```
DebtScore = 100 x (0.30*R + 0.25*F + 0.20*C + 0.15*L + 0.10*M)
```

| Factor | Meaning | Formula |
|---|---|---|
| R | Redundancy | (LLM calls inside duplicate/merge groups - 1 per group) / total LLM calls |
| F | Failure/retry pressure | min(retry_rate / 0.20, 1) |
| C | Cost overshoot | max(0, 1 - target_cost / actual_cost) |
| L | Latency overshoot | max(0, 1 - target_latency / actual_latency) |
| M | Hidden coupling | nodes with non-adjacent expression refs / total nodes |

- Demo targets: INR 3 per run, 8 seconds.
- If a target is unset, that factor is excluded and the remaining weights are renormalized.
- Bands: 0-30 green, 31-60 yellow, 61-100 red.
- The weights are heuristic, not empirically derived. Never claim otherwise.

Worked example:
- Before: R .60, F .50, C .40, L .33, M .44 -> **48**
- After: R 0, F .50, C 0, L .11, M .29 -> **17**

### 6.3 Patch types
- **DEDUPE**: remove a duplicate LLM node and redirect its consumers to the surviving node.
- **CONSOLIDATE**: merge several LLM nodes into one node with a combined prompt/schema.

A patch is stored as an **operations list**, never as a full redacted JSON:

```json
{
  "patch_id": "p_001",
  "base_version": "<versionId or updatedAt>",
  "ops": [
    {"op": "remove_node", "node": "Summary B", "redirect_to": "Summary A"},
    {"op": "rewrite_refs", "from": "Summary B", "to": "Summary A"},
    {"op": "merge_llm_nodes", "nodes": ["Skills", "Fit"], "new_name": "Skills+Fit"}
  ]
}
```

Why ops: we redact secrets before analysis. If we pushed the redacted JSON back, n8n would be overwritten with `***REDACTED***`. Ops are applied to the **freshly fetched original JSON in memory**, so real values are never lost.

### 6.4 Replay testing
- Real executions give the recorded outputs of the OLD workflow. We do not rerun the old one.
- DEDUPE is testable by reusing recorded outputs.
- CONSOLIDATE needs a merged LLM run:
  - **Mock mode**: recorded or stub outputs, offline-safe.
  - **Live mode**: allowlisted proxy, temperature 0, 3 runs per fixture.
- Side effects (DB write, email, HTTP) are **stubbed and compared**, never executed.

A fixture passes only if all hold:
1. Score within +/-5.
2. Identical decision.
3. Output schema valid.
4. Same stubbed side effects.
5. No new errors.

### 6.5 Self-repair loop
"Self-healing" here means **healing the patch**, not fixing live runtime errors.
- If replay fails, failure details go to an LLM that proposes a revised patch.
- Max 3 attempts.
- Fixtures: **repair set 20 + held-out set 10** (minimum 14 + 6).
- Held-out failure details are **never** fed back to repair.
- Statistical honesty: rule-of-three, upper bound about 3/N (about 10% at N=30, about 15% at N=20).
- Report wording: **"Tested on N fixtures, no failures observed."** Never "100% safe" or "proven".

### 6.6 Validator suite (tests the tester)
10 deliberately bad patches must be rejected:
1. Delete a required node
2. Reverse a branch
3. Rename a field
4. Remove a DB write
5. Add an unauthorized network call
6. Change the scoring prompt
7. Remove a retry
8. Merge non-equivalent nodes
9. Remove schema validation
10. Break the output format

Report the real `caught/10`, whatever it is. Do not hide misses.

### 6.7 Safe write-back (Applier)

| Mode | Behavior | Status |
|---|---|---|
| A | Create a new INACTIVE copy named `[EntropyAI v2] <name>` | Default, used in demo |
| B | Update in place, keep the `active` flag | Optional |
| C | Live in-place update, typed workflow-name confirmation | Roadmap only, off |

Applier sequence:
1. Approval gate (human clicked approve)
2. Fresh fetch of the workflow
3. Version check (`versionId` / `updatedAt`); abort if changed since analysis
4. Backup the current JSON
5. Apply ops to original JSON in memory + dangling-reference check
6. Write to n8n
7. Re-fetch and compare canonical hash (ignore server-generated fields); rollback on mismatch
8. Write audit log entry

EntropyAI never activates the workflow.

## 7. Feature list

Priority order (all wanted):
1. **Why? Card**: explains each finding with evidence
2. **Graph animation**: React Flow, nodes merge or disappear
3. **Live Debt Score meter**
4. **Self-healing loop view**: attempt 1 fail -> attempt 2 pass
5. **Validator test view**: caught/10
6. **Workflow Pull Request**: diff, evidence, approve/reject
7. **What-If Sandbox**: instant formula-based estimate on a graph copy; no LLM, no replay; labeled "Estimated, not tested"; never enough to approve
8. **One-page Approval Report**: PDF/print

Also: connect/import/graph, patch engine, replay test, safe write-back + rollback.
Bonus: read-only MCP server wrapper, n8n connector template.
Judge focus: **replay, self-repair, Pull Request.**

## 8. Main demo scenario

Recruitment screening workflow, 9 nodes, 5 LLM calls, Debt Score **48** (yellow).

1. Summary A and Summary B are duplicates (identical outputs in 45/45 runs).
2. Skills / Experience / Fit are a merge candidate.
3. **Attempt 1** merges into 2 calls. It fails 3 fixtures on Experience (score drift of 9-15 points).
4. Failure details go to repair.
5. **Attempt 2** uses 3 calls: Summary, Skills+Fit, separate Experience. It passes **20/20** repair and **10/10** held-out.
6. Fairness check: 4/4 name-swap pairs within +/-2.
7. Result: calls 5 -> 3, cost INR 5 -> 3 per run (about INR 5,000 -> 3,000 per month), Debt Score 48 -> 17.
8. Human approves in the Pull Request view.
9. Mode A creates an inactive copy; re-fetch hash verified.

Other demo cases:
- **Bad patch**: removes "Save Record" -> rejected for side-effect mismatch, not repaired.
- **Dead node**: never-executed node is flagged only.
- **Loop workflow**: returns `OUT_OF_SCOPE`.
- **Stale workflow**: changed in n8n after analysis -> write aborted.
- **No execution data**: falls back to synthetic traces.
- **Sandbox**: estimate 5 -> 4 calls, 48 -> 41, INR 5,000 -> 4,000, labeled "Estimated, not tested".

## 9. Positioning

- LangSmith, Langfuse, Arize Phoenix and similar tools observe and evaluate runs, including dataset evals [VERIFY].
- EntropyAI's angle: it ties evaluation to a **structural graph patch** with held-out testing, a repair loop, an approval Pull Request and safe write-back. Their traces can be inputs.
- Never say "they don't do X" or "nobody does this" without verification.
- Theme: AI automation reliability and optimization (LLMOps/AIOps): cost governance, reliability, human-in-the-loop trust.

## 10. Honesty rules (apply to UI, report and pitch)

- No self-assigned novelty score.
- No "proves", "guaranteed", "100% safe", "parity proven".
- Use: "Tested on N fixtures, no failures observed."
- Label estimates as "Estimated, not tested".
- Show real validator `caught/10`.
- State clearly: equivalence of LLM outputs is **sampled, not proven**.

## 11. Known risks

| Risk | Mitigation |
|---|---|
| LLM-merge validation is the hardest part | Mock mode first; Live mode only after Mock works |
| MCP/n8n capability unknown | Feasibility tests T1-T8 in hours 0-2; REST and File fallbacks |
| Debt Score weights are heuristic | Say so openly; show factor breakdown |
| LLM equivalence only sampled | Held-out set + honest wording |
| Fixtures may be synthetic | Label source (real / synthetic) in report |
| Demo depends on live n8n | Cached snapshot for fully offline demo |

## 12. Glossary

- **Debt Score**: 0-100 measure of workflow waste (higher = worse).
- **Fixture**: one recorded execution input with expected old output, used in replay.
- **Held-out set**: fixtures never shown to the repair step.
- **Patch**: ops list that transforms the workflow.
- **Mock/Live replay**: stubbed LLM outputs vs real LLM calls through an allowlisted proxy.
- **Mode A/B/C**: write-back modes.
- **Pull Request (PR)**: the approval screen with diff and evidence.