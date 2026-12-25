"""Application services orchestrating analysis, patches, replay, repair, validator, PR and apply."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from uuid import uuid4

from app.analyzer import analyze_workflow, graph_payload
from app.applier import Applier
from app.config import Settings
from app.errors import (
    ApprovalRequiredError,
    NotFoundError,
    PatchApplyError,
    ValidationError,
)
from app.graph import cycle_nodes, hidden_references, version_marker
from app.models.core import (
    AnalysisResponse,
    ConnectResponse,
    Finding,
    ScoreBreakdown,
    TraceMetrics,
    WorkflowDetailResponse,
    WorkflowMeta,
)
from app.models.patch import Patch, ProposePatchResponse
from app.models.pr import (
    ApplyResult,
    ApprovalModel,
    PullRequestModel,
    ReportResponse,
    SandboxEstimate,
    SandboxRequest,
)
from app.models.replay import (
    AnalyzeRequest,
    ApprovalRequest,
    FairnessSummary,
    Fixture,
    PatchProposalRequest,
    RepairRunRequest,
    RepairRunResponse,
    ReplayOutcome,
    ReplayRunResponse,
    ValidatorRunResponse,
)
from app.patches.estimator import estimate_after
from app.patches.generator import propose_patch
from app.redact import redact_data
from app.repair.llm_client import get_llm_client
from app.repair.loop import run_repair_loop
from app.repair.repairer import get_repairer
from app.replay.engine import replay_patch
from app.replay.fairness import check_fairness, load_fairness_pairs
from app.replay.fixtures import load_or_generate_fixtures
from app.report.builder import build_report, render_report_html
from app.sandbox import estimate_what_if
from app.sources.factory import create_workflow_source
from app.sources.file_source import utc_now
from app.store import Store
from app.traces.factory import load_traces
from app.validator import run_validator_suite


@dataclass
class AnalysisContext:
    workflow_id: str
    workflow_name: str
    original: dict
    redacted: dict
    scope_status: str = "OK"
    findings: list[Finding] = field(default_factory=list)
    score: ScoreBreakdown | None = None
    metrics: TraceMetrics = field(default_factory=TraceMetrics)
    nodes: list = field(default_factory=list)
    edges: list = field(default_factory=list)
    trace_source: str = "synthetic"
    note: str = ""
    version: str = ""
    traces: list = field(default_factory=list)
    loop_nodes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


class EntropyAIService:
    """High-level operations behind the API routers."""

    def __init__(self, settings: Settings, store: Store | None = None) -> None:
        self.settings = settings
        self.store = store or Store(settings.database_url)
        self.source = create_workflow_source(settings)

    # -- connect / workflows ------------------------------------------------------
    def connect(self) -> ConnectResponse:
        """Check the configured workflow source and report the active modes."""
        workflows = self.source.list_workflows()
        return ConnectResponse(
            connected=True,
            source_mode=self.settings.source_mode,
            trace_mode=self.settings.trace_mode,
            replay_mode=self.settings.replay_mode,
            workflow_count=len(workflows),
            message=f"Connected using {self.settings.source_mode} source",
        )

    def list_workflows(self) -> list[WorkflowMeta]:
        """List workflows from the configured source."""
        return self.source.list_workflows()

    def import_workflow(self, payload: dict) -> WorkflowMeta:
        """Store an uploaded n8n workflow JSON locally and return its metadata."""
        from app.sources.file_source import _slug
        from app.sources.file_source import utc_now as _now

        if not isinstance(payload, dict):
            raise ValidationError("Request body must be a workflow JSON object")
        data = payload.get("workflow") if isinstance(payload.get("workflow"), dict) and "nodes" not in payload else payload
        if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
            raise ValidationError("Workflow JSON must contain a 'nodes' list")
        if not isinstance(data.get("connections"), dict):
            raise ValidationError("Workflow JSON must contain a 'connections' object")
        if self.settings.source_mode.lower() != "file":
            raise ValidationError(
                "Workflow upload is only available in file mode; set SOURCE_MODE=file or fetch it from n8n"
            )
        workflow = copy.deepcopy(data)
        for index, node in enumerate(workflow["nodes"]):
            if not isinstance(node, dict) or not node.get("name"):
                raise ValidationError(f"Node at index {index} is missing a name")
            node.setdefault("id", f"node_{index + 1}")
            node.setdefault("type", "n8n-nodes-base.noOp")
            node.setdefault("parameters", {})
        names = [node["name"] for node in workflow["nodes"]]
        if len(names) != len(set(names)):
            raise ValidationError("Workflow has duplicate node names")
        for source_name, outputs in list(workflow["connections"].items()):
            if not isinstance(outputs, dict):
                raise ValidationError(f"Invalid connections entry for '{source_name}'")
        workflow_id = str(workflow.get("id") or f"wf_{_slug(str(workflow.get('name', 'uploaded')))}")
        workflow["id"] = workflow_id
        workflow["name"] = str(workflow.get("name") or workflow_id)
        now = _now()
        if not workflow.get("versionId"):
            workflow["versionId"] = str(workflow.get("updatedAt") or f"v_{uuid4().hex[:8]}")
        workflow["updatedAt"] = str(workflow.get("updatedAt") or now)
        workflow["createdAt"] = str(workflow.get("createdAt") or now)
        workflow["active"] = bool(workflow.get("active", False))
        uploads_dir = self.settings.workflows_dir / "uploaded"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        for stale in uploads_dir.glob("*.json"):
            try:
                existing = json.loads(stale.read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(existing.get("id")) == workflow_id:
                stale.unlink()
        path = uploads_dir / f"{workflow_id}.json"
        path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")
        return WorkflowMeta(
            id=workflow_id,
            name=workflow["name"],
            active=workflow["active"],
            version_marker=version_marker(workflow),
            node_count=len(workflow["nodes"]),
            updated_at=workflow.get("updatedAt"),
        )

    # -- analysis -----------------------------------------------------------------
    def _build_context(
        self,
        workflow_id: str,
        target_cost: float | None = None,
        target_latency: float | None = None,
    ) -> AnalysisContext:
        original = self.source.get_workflow(workflow_id)
        redacted = redact_data(original)
        workflow_name = str(original.get("name", workflow_id))
        loop_nodes = cycle_nodes(redacted)
        warnings: list[str] = []
        if loop_nodes:
            preview = ", ".join(loop_nodes[:5]) + ("..." if len(loop_nodes) > 5 else "")
            warnings.append(
                f"Loop detected involving {len(loop_nodes)} node(s) ({preview}). The workflow is "
                "still scored and safe patches are suggested; loop nodes are excluded from merge "
                "and dedupe operations."
            )
        trace_result = load_traces(self.settings, self.source, workflow_id, redacted)
        findings, score, metrics = analyze_workflow(
            redacted,
            trace_result.traces,
            self.settings,
            target_cost=target_cost,
            target_latency=target_latency,
        )
        nodes, edges = graph_payload(redacted, findings)
        return AnalysisContext(
            workflow_id=workflow_id,
            workflow_name=workflow_name,
            original=original,
            redacted=redacted,
            scope_status="OK",
            findings=findings,
            score=score,
            metrics=metrics,
            nodes=nodes,
            edges=edges,
            trace_source=trace_result.trace_source,
            note=trace_result.note,
            version=version_marker(redacted),
            traces=trace_result.traces,
            loop_nodes=loop_nodes,
            warnings=warnings,
        )

    def _fixtures_for(
        self, workflow_id: str, redacted: dict, traces: list, trace_source: str
    ) -> list[Fixture]:
        """Fixtures for any workflow: scripted demo fixtures or auto-derived from executions."""
        return load_or_generate_fixtures(
            self.settings, workflow_id, redacted, traces, trace_source
        )

    def _context_from_stored(self, analysis: dict) -> AnalysisContext:
        workflow_id = analysis["workflow_id"]
        target_cost = analysis.get("score", {}).get("metrics", {}).get("target_cost_inr")
        target_latency = analysis.get("score", {}).get("metrics", {}).get("target_latency_s")
        return self._build_context(workflow_id, target_cost, target_latency)

    def analyze(self, request: AnalyzeRequest) -> AnalysisResponse:
        """Analyze a workflow: graph, findings and Debt Score (or raise OUT_OF_SCOPE)."""
        context = self._build_context(
            request.workflow_id, request.target_cost_inr, request.target_latency_s
        )
        analysis_id = f"an_{uuid4().hex[:10]}"
        now = utc_now()
        response = AnalysisResponse(
            analysis_id=analysis_id,
            workflow_id=context.workflow_id,
            workflow_name=context.workflow_name,
            scope_status=context.scope_status,
            nodes=context.nodes,
            edges=context.edges,
            findings=context.findings,
            score=context.score,
            runs_used=context.metrics.executions_used,
            runs_ignored=context.metrics.executions_ignored,
            trace_source=context.trace_source,
            source_mode=self.settings.source_mode,
            replay_mode=self.settings.replay_mode,
            version_marker=context.version,
            created_at=now,
            loop_nodes=context.loop_nodes,
            warnings=context.warnings,
        )
        self.store.save_analysis(response.model_dump())
        return response

    def get_workflow_detail(self, workflow_id: str) -> WorkflowDetailResponse:
        """Return the redacted graph, scope, findings and Debt Score for one workflow."""
        context = self._build_context(workflow_id)
        return WorkflowDetailResponse(
            workflow_id=context.workflow_id,
            name=context.workflow_name,
            version_marker=context.version,
            scope_status="OK" if context.scope_status == "OK" else "OUT_OF_SCOPE",
            nodes=context.nodes,
            edges=context.edges,
            score=context.score,
            findings=context.findings,
            trace_source=context.trace_source,
            source_mode=self.settings.source_mode,
            created_at=utc_now(),
            loop_nodes=context.loop_nodes,
            warnings=context.warnings,
        )

    def get_analysis(self, analysis_id: str) -> AnalysisResponse:
        """Return a stored analysis."""
        analysis = self.store.get_analysis(analysis_id)
        if analysis is None:
            raise NotFoundError(f"Analysis '{analysis_id}' not found")
        return AnalysisResponse.model_validate(analysis)

    # -- patches ------------------------------------------------------------------
    def _resolve_analysis(self, workflow_id: str | None, analysis_id: str | None) -> dict:
        if analysis_id:
            analysis = self.store.get_analysis(analysis_id)
            if analysis is None:
                raise NotFoundError(f"Analysis '{analysis_id}' not found")
            return analysis
        if not workflow_id:
            raise ValidationError("Provide workflow_id or analysis_id")
        analysis = self.store.latest_analysis_for_workflow(workflow_id)
        if analysis is None:
            analysis = self.analyze(AnalyzeRequest(workflow_id=workflow_id)).model_dump()
        return analysis

    def propose_patch(self, request: PatchProposalRequest) -> ProposePatchResponse:
        """Generate and store the initial patch for a workflow from its analysis."""
        analysis = self._resolve_analysis(request.workflow_id, request.analysis_id)
        context = self._context_from_stored(analysis)
        findings = [Finding.model_validate(item) for item in analysis["findings"]]
        score_before = ScoreBreakdown.model_validate(analysis["score"])
        try:
            patch = propose_patch(context.redacted, findings, request.strategy)
        except PatchApplyError as exc:
            raise ValidationError(exc.message, details=exc.details) from exc
        patched, score_after, llm_before, llm_after, cost_before, cost_after = estimate_after(
            context.redacted,
            patch.ops,
            findings,
            context.metrics,
            self.settings,
            target_cost=score_before.metrics.get("target_cost_inr"),
            target_latency=score_before.metrics.get("target_latency_s"),
        )
        self.store.save_patch(context.workflow_id, analysis["analysis_id"], patch.model_dump(), "PROPOSED")
        return ProposePatchResponse(
            patch=patch,
            analysis_id=analysis["analysis_id"],
            score_before=score_before,
            score_after=score_after,
            llm_calls_before=llm_before,
            llm_calls_after=llm_after,
            cost_per_run_before=cost_before,
            cost_per_run_after=cost_after,
        )

    # -- sandbox ------------------------------------------------------------------
    def sandbox_estimate(self, request: SandboxRequest) -> SandboxEstimate:
        """Return a formula-only what-if estimate (labeled Estimated, not tested)."""
        analysis = self._resolve_analysis(request.workflow_id, request.analysis_id)
        context = self._context_from_stored(analysis)
        findings = [Finding.model_validate(item) for item in analysis["findings"]]
        score_before = ScoreBreakdown.model_validate(analysis["score"])
        return estimate_what_if(
            workflow=context.redacted,
            findings=findings,
            metrics=context.metrics,
            settings=self.settings,
            action=request.action,
            target_nodes=request.target_nodes,
            target_cost=score_before.metrics.get("target_cost_inr"),
            target_latency=score_before.metrics.get("target_latency_s"),
        )

    # -- replay runs --------------------------------------------------------------
    def start_replay_run(
        self, patch_id: str, split: str = "all", mode: str | None = None
    ) -> ReplayRunResponse:
        """Create a replay run record and return it immediately (execution happens next)."""
        patch_row = self.store.get_patch(patch_id)
        if patch_row is None:
            raise NotFoundError(f"Patch '{patch_id}' not found")
        run_id = f"rr_{uuid4().hex[:10]}"
        payload = ReplayRunResponse(
            run_id=run_id, patch_id=patch_id, split=split, mode=mode or self.settings.replay_mode,
            status="REPLAYING", created_at=utc_now(),
        ).model_dump()
        self.store.save_replay_run(payload)
        return ReplayRunResponse.model_validate(payload)

    def execute_replay_run(self, run_id: str) -> ReplayRunResponse:
        """Execute a replay run, persist progress/results and return the final payload."""
        run = self.store.get_replay_run(run_id)
        if run is None:
            raise NotFoundError(f"Replay run '{run_id}' not found")
        patch_row = self.store.get_patch(run["patch_id"])
        if patch_row is None:
            raise NotFoundError(f"Patch '{run['patch_id']}' not found")
        workflow_id = patch_row["_workflow_id"]
        workflow = redact_data(self.source.get_workflow(workflow_id))
        patch = Patch.model_validate(patch_row)
        split = run.get("split", "all")
        trace_result = load_traces(self.settings, self.source, workflow_id, workflow)
        all_fixtures = self._fixtures_for(
            workflow_id, workflow, trace_result.traces, trace_result.trace_source
        )
        if split in ("repair", "heldout"):
            fixtures = [fixture for fixture in all_fixtures if fixture.split == split]
        else:
            fixtures = all_fixtures
        outcome = replay_patch(
            workflow,
            patch,
            fixtures,
            self.settings,
            mode=run.get("mode") or self.settings.replay_mode,
            split=split,
            llm_client=get_llm_client(self.settings),
        )
        self.store.set_patch_status(patch.patch_id, outcome.status)
        final = ReplayRunResponse(
            run_id=run_id,
            patch_id=patch.patch_id,
            split=split,
            mode=outcome.mode,
            status=outcome.status,
            progress=outcome.total,
            total=outcome.total,
            passed=outcome.passed,
            failed=outcome.failed,
            results=outcome.results,
            created_at=run.get("created_at", ""),
            finished_at=utc_now(),
        )
        self.store.save_replay_run(final.model_dump())
        return final

    def get_replay_run(self, run_id: str) -> ReplayRunResponse:
        """Return a replay run's current state."""
        run = self.store.get_replay_run(run_id)
        if run is None:
            raise NotFoundError(f"Replay run '{run_id}' not found")
        return ReplayRunResponse.model_validate(run)

    # -- repair runs --------------------------------------------------------------
    def start_repair_run(self, request: RepairRunRequest) -> RepairRunResponse:
        """Create a repair run record and return it immediately (execution happens next)."""
        if self.source.get_workflow(request.workflow_id) is None:
            raise NotFoundError(f"Workflow '{request.workflow_id}' not found")
        run_id = f"rep_{uuid4().hex[:10]}"
        payload = RepairRunResponse(
            run_id=run_id,
            workflow_id=request.workflow_id,
            status="REPLAYING",
            created_at=utc_now(),
        ).model_dump()
        self.store.save_repair_run(payload)
        return RepairRunResponse.model_validate(payload)

    def execute_repair_run(
        self, run_id: str, strategy: str = "consolidate", max_attempts: int | None = None
    ) -> RepairRunResponse:
        """Run the full propose -> replay -> repair -> held-out -> fairness pipeline."""
        run = self.store.get_repair_run(run_id)
        if run is None:
            raise NotFoundError(f"Repair run '{run_id}' not found")
        workflow_id = run["workflow_id"]
        context = self._build_context(workflow_id)
        all_fixtures = self._fixtures_for(
            workflow_id, context.redacted, context.traces, context.trace_source
        )
        repair_fixtures = [fixture for fixture in all_fixtures if fixture.split == "repair"]
        heldout_fixtures = [fixture for fixture in all_fixtures if fixture.split == "heldout"]
        if not repair_fixtures or not heldout_fixtures:
            raise ValidationError(
                "Not enough execution traces to build fixtures for this workflow",
                details={"repair": len(repair_fixtures), "heldout": len(heldout_fixtures)},
            )
        pairs = load_fairness_pairs(self.settings) if workflow_id == "wf_recruitment" else []
        score_before = context.score
        initial_patch = propose_patch(context.redacted, context.findings, strategy)
        repairer = get_repairer(self.settings)
        llm_client = get_llm_client(self.settings)
        result = run_repair_loop(
            workflow=context.redacted,
            initial_patch=initial_patch,
            repair_fixtures=repair_fixtures,
            heldout_fixtures=heldout_fixtures,
            findings=context.findings,
            settings=self.settings,
            repairer=repairer,
            llm_client=llm_client,
            max_attempts=max_attempts or self.settings.max_repair_attempts,
        )
        final_patch = result.patch
        fairness: FairnessSummary | None = None
        score_after: ScoreBreakdown | None = None
        report_metrics: dict = {}
        if final_patch is not None:
            try:
                fairness = (
                    check_fairness(context.redacted, final_patch, pairs, self.settings)
                    if pairs
                    else None
                )
                patched, score_after, llm_before, llm_after, cost_before, cost_after = estimate_after(
                    context.redacted,
                    final_patch.ops,
                    context.findings,
                    context.metrics,
                    self.settings,
                    target_cost=score_before.metrics.get("target_cost_inr") if score_before else None,
                    target_latency=score_before.metrics.get("target_latency_s") if score_before else None,
                )
                monthly = self.settings.monthly_runs_assumption
                report_metrics = {
                    "before": {
                        "llm_calls": llm_before,
                        "cost_per_run": cost_before,
                        "monthly_cost": round(cost_before * monthly, 2),
                        "score": score_before.score if score_before else None,
                        "nodes": len(context.redacted.get("nodes", [])),
                        "hidden_refs": len(hidden_references(context.redacted)),
                    },
                    "after": {
                        "llm_calls": llm_after,
                        "cost_per_run": cost_after,
                        "monthly_cost": round(cost_after * monthly, 2),
                        "score": score_after.score,
                        "nodes": len(patched.get("nodes", [])),
                        "hidden_refs": len(hidden_references(patched)),
                    },
                }
            except PatchApplyError:
                fairness = None
        candidate_workflow = None
        if final_patch is not None:
            try:
                from app.patches.ops import apply_patch_to_original

                candidate_workflow = apply_patch_to_original(context.redacted, final_patch.ops)
            except Exception:
                candidate_workflow = None
        if final_patch is not None:
            self.store.save_patch(
                workflow_id,
                run.get("analysis_id") or "",
                final_patch.model_dump(),
                "PASSED" if result.final == "PASSED" else "FAILED",
            )
        if result.final != "PASSED" and final_patch is not None:
            self.store.set_patch_status(final_patch.patch_id, "FAILED")
        payload = RepairRunResponse(
            run_id=run_id,
            workflow_id=workflow_id,
            status="PASSED" if result.final == "PASSED" else "FAILED",
            final=result.final,
            final_reason=result.reason,
            patch=final_patch,
            candidate_workflow=candidate_workflow,
            attempts=result.attempts,
            repair_summary=result.repair_summary,
            heldout_summary=result.heldout_summary,
            fairness=fairness,
            score_before=score_before,
            score_after=score_after,
            report=report_metrics,
            created_at=run.get("created_at", ""),
            finished_at=utc_now(),
        )
        self.store.save_repair_run(payload.model_dump())
        return payload

    def get_repair_run(self, run_id: str) -> RepairRunResponse:
        """Return a repair run's current state."""
        run = self.store.get_repair_run(run_id)
        if run is None:
            raise NotFoundError(f"Repair run '{run_id}' not found")
        return RepairRunResponse.model_validate(run)

    def list_repair_runs(self) -> list[RepairRunResponse]:
        """Return all stored repair runs, oldest first."""
        return [RepairRunResponse.model_validate(item) for item in self.store.list_repair_runs()]

    # -- validator ----------------------------------------------------------------
    def run_validator(self, workflow_id: str = "wf_recruitment") -> ValidatorRunResponse:
        """Run the 10 bad-patch validator suite and store the honest result."""
        context = self._build_context(workflow_id)
        fixtures = self._fixtures_for(
            workflow_id, context.redacted, context.traces, context.trace_source
        )
        result = run_validator_suite(context.redacted, fixtures, self.settings)
        result.workflow_id = workflow_id
        self.store.save_validator_run(result.model_dump())
        return result

    def get_validator_run(self, run_id: str) -> ValidatorRunResponse:
        """Return a stored validator run."""
        run = self.store.get_validator_run(run_id)
        if run is None:
            raise NotFoundError(f"Validator run '{run_id}' not found")
        return ValidatorRunResponse.model_validate(run)

    # -- pull requests ------------------------------------------------------------
    def create_pull_request(self, workflow_id: str, repair_run_id: str) -> PullRequestModel:
        """Build a Workflow Pull Request from a passing repair run."""
        repair_run = self.store.get_repair_run(repair_run_id)
        if repair_run is None:
            raise NotFoundError(f"Repair run '{repair_run_id}' not found")
        if repair_run.get("final") != "PASSED" or not repair_run.get("patch"):
            raise ValidationError(
                "Cannot build a pull request: repair run did not pass",
                details={"final": repair_run.get("final"), "reason": repair_run.get("final_reason", "")},
            )
        if repair_run.get("workflow_id") != workflow_id:
            raise ValidationError("Repair run belongs to a different workflow")
        original = self.source.get_workflow(workflow_id)
        workflow_name = str(original.get("name", workflow_id))
        validator = self.store.latest_validator_run()
        attempts = repair_run.get("attempts", [])
        attempt_summary = [
            {
                "attempt": attempt.get("attempt"),
                "repair_passed": attempt.get("repair_passed"),
                "repair_total": attempt.get("repair_total"),
                "heldout_passed": attempt.get("heldout_passed"),
                "heldout_total": attempt.get("heldout_total"),
                "outcome": attempt.get("outcome"),
                "repairer": attempt.get("repairer", ""),
                "failures": attempt.get("failures", []),
                "ops": attempt.get("patch", {}).get("ops", []),
            }
            for attempt in attempts
        ]
        patch = Patch.model_validate(repair_run["patch"])
        pr = PullRequestModel(
            pr_id=f"pr_{uuid4().hex[:10]}",
            workflow_id=workflow_id,
            workflow_name=workflow_name,
            analysis_id="",
            patch=patch,
            score_before=ScoreBreakdown.model_validate(repair_run["score_before"]),
            score_after=ScoreBreakdown.model_validate(repair_run["score_after"]),
            replay_summary=ReplayOutcome.model_validate(repair_run["repair_summary"]),
            heldout_summary=ReplayOutcome.model_validate(repair_run["heldout_summary"]),
            fairness=(
                FairnessSummary.model_validate(repair_run["fairness"])
                if repair_run.get("fairness")
                else None
            ),
            validator_caught=validator.get("caught") if validator else None,
            validator_total=validator.get("total") if validator else None,
            validator_run_id=validator.get("run_id") if validator else None,
            status="PASSED",
            created_at=utc_now(),
            risks=list(patch.risks),
            metrics_before=repair_run.get("report", {}).get("before", {}),
            metrics_after=repair_run.get("report", {}).get("after", {}),
            repair_attempts=attempt_summary,
            final_reason=repair_run.get("final_reason", ""),
        )
        self.store.save_pull_request(pr.model_dump())
        return pr

    def get_pull_request(self, pr_id: str) -> PullRequestModel:
        """Return one stored pull request."""
        pr = self.store.get_pull_request(pr_id)
        if pr is None:
            raise NotFoundError(f"Pull request '{pr_id}' not found")
        return PullRequestModel.model_validate(pr)

    def list_pull_requests(self) -> list[PullRequestModel]:
        """Return all stored pull requests, oldest first."""
        return [PullRequestModel.model_validate(item) for item in self.store.list_pull_requests()]

    def approve_pull_request(self, pr_id: str, request: ApprovalRequest) -> ApprovalModel:
        """Record a human approval; requires passing replay and a completed validator run."""
        pr = self.store.get_pull_request(pr_id)
        if pr is None:
            raise NotFoundError(f"Pull request '{pr_id}' not found")
        if pr.get("status") != "PASSED":
            raise ApprovalRequiredError(
                f"Pull request status is {pr.get('status')}; only a PASSED pull request can be approved"
            )
        if pr.get("validator_caught") is None:
            raise ApprovalRequiredError(
                "Validator suite must be run before approval",
                details={"pr_id": pr_id},
            )
        if request.write_mode not in ("A", "B"):
            raise ValidationError("Only write modes A and B are allowed; mode C is disabled")
        approval = ApprovalModel(
            approval_id=f"ap_{uuid4().hex[:10]}",
            pr_id=pr_id,
            patch_id=pr["patch"]["patch_id"],
            approved_by=request.approved_by,
            decision="approved",
            reason="",
            write_mode=request.write_mode,
            created_at=utc_now(),
        )
        self.store.save_approval(approval.model_dump())
        self.store.update_pull_request_payload(
            pr_id, {"status": "APPROVED", "approval_id": approval.approval_id}
        )
        self.store.add_audit(
            actor=request.approved_by,
            action="approve",
            workflow_id=pr["workflow_id"],
            patch_id=approval.patch_id,
            result="APPROVED",
        )
        return approval

    def reject_pull_request(self, pr_id: str, reason: str = "", rejected_by: str = "human") -> PullRequestModel:
        """Record a human rejection of a pull request."""
        pr = self.store.get_pull_request(pr_id)
        if pr is None:
            raise NotFoundError(f"Pull request '{pr_id}' not found")
        if pr.get("status") != "PASSED":
            raise ValidationError(f"Pull request status is {pr.get('status')}; cannot reject")
        self.store.set_pull_request_status(pr_id, "REJECTED")
        self.store.add_audit(
            actor=rejected_by,
            action="reject",
            workflow_id=pr["workflow_id"],
            patch_id=pr["patch"]["patch_id"],
            result=f"REJECTED: {reason}" if reason else "REJECTED",
        )
        return self.get_pull_request(pr_id)

    # -- apply / report / audit ---------------------------------------------------
    def apply_patch(self, approval_id: str, mode: str | None = None, actor: str = "human") -> ApplyResult:
        """Apply an approved patch through the gated Applier."""
        applier = Applier(self.source, self.store, self.settings)
        return applier.apply(approval_id=approval_id, mode=mode, actor=actor)

    def rollback_pull_request(self, pr_id: str, actor: str = "human") -> dict:
        """Roll back an applied pull request (delete Mode A copy or restore Mode B backup)."""
        applier = Applier(self.source, self.store, self.settings)
        return applier.rollback(pr_id, actor=actor)

    def verify_applied(self, pr_id: str, actor: str = "human") -> dict:
        """Re-fetch an applied copy and compare its hash against the recorded after_hash."""
        applier = Applier(self.source, self.store, self.settings)
        return applier.verify_applied(pr_id, actor=actor)

    def get_report(self, pr_id: str) -> ReportResponse:
        """Build the one-page Approval Report data and printable HTML."""
        pr = self.get_pull_request(pr_id)
        report = build_report(pr)
        return ReportResponse(
            pr_id=pr_id,
            report=report,
            html=render_report_html(report),
            generated_at=report["generated_at"],
        )

    def list_audit(self, workflow_id: str | None = None):
        """Return the append-only audit log."""
        return self.store.list_audit(workflow_id)


__all__ = ["AnalysisContext", "EntropyAIService"]
