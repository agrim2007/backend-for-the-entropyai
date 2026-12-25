"""Deterministic synthetic execution traces for offline mode and tests."""

from __future__ import annotations

import hashlib
import random
from datetime import UTC, datetime, timedelta

from app.graph import (
    is_llm_node,
    is_trigger_node,
    node_names,
    topological_order,
    version_marker,
)
from app.models.workflow import ExecutionMeta, NodeRun, Trace
from app.redact import redact_data
from app.sources.file_source import utc_now

DEFAULT_RUNS = 45
DEFAULT_OLDER_RUNS = 5
RETRY_RUN_INDEXES = {7, 19, 28, 37, 44}


def _node_duration_ms(node: dict) -> int:
    if is_trigger_node(node):
        return 0
    if is_llm_node(node):
        return 1000 if "fit" in str(node.get("name", "")).lower() else 2000
    return 1000


def _llm_output(workflow_id: str, node: dict, run_index: int) -> dict:
    params = node.get("parameters") or {}
    seed_text = f"{workflow_id}|{params.get('text', '')}|{run_index}"
    seed = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(seed)
    schema = params.get("response_schema") or {}
    if "summary" in schema:
        openers = ["Strong", "Solid", "Promising", "Mixed", "Relevant"]
        return {"summary": f"{openers[rng.randrange(len(openers))]} candidate profile #{run_index}"}
    if "score" in schema:
        return {"score": rng.randint(55, 92)}
    return {"result": f"synthetic-{run_index}"}


class SyntheticTraceSource:
    """TraceSource that generates deterministic executions with controlled duplicates and retries."""

    mode = "synthetic"

    def __init__(
        self,
        workflow_source,
        n_runs: int = DEFAULT_RUNS,
        older_runs: int = DEFAULT_OLDER_RUNS,
    ) -> None:
        self.workflow_source = workflow_source
        self.n_runs = n_runs
        self.older_runs = older_runs
        self._cache: dict[str, list[Trace]] = {}
        self._by_execution: dict[str, Trace] = {}

    def _generate(self, workflow: dict) -> list[Trace]:
        workflow_id = str(workflow.get("id", "workflow"))
        current_version = version_marker(workflow)
        nodes_by_name = {node["name"]: node for node in workflow.get("nodes", [])}
        order = topological_order(workflow)
        llm_count = sum(1 for node in workflow.get("nodes", []) if is_llm_node(node))
        retry_node = next(
            (name for name in order if "fit" in name.lower() and is_llm_node(nodes_by_name[name])),
            None,
        )
        forever_skipped = {
            name for name in order if "manual review" in name.lower()
        }
        base_time = datetime(2026, 1, 10, 9, 0, 0, tzinfo=UTC)
        traces: list[Trace] = []
        total = self.n_runs + self.older_runs

        for index in range(1, total + 1):
            matching = index <= self.n_runs
            version_id = current_version if matching else f"prev-{current_version or 'v0'}"
            execution_nodes = [name for name in order if name not in forever_skipped]
            if not matching and execution_nodes:
                execution_nodes = execution_nodes[:-1]
            node_runs: list[NodeRun] = []
            cursor = 0
            for name in execution_nodes:
                node = nodes_by_name[name]
                duration = _node_duration_ms(node)
                retries = 0
                if (
                    matching
                    and retry_node is not None
                    and name == retry_node
                    and index in RETRY_RUN_INDEXES
                ):
                    retries = 1
                if is_llm_node(node):
                    output = _llm_output(workflow_id, node, index)
                else:
                    output = {"ok": True, "items": 1}
                node_runs.append(
                    NodeRun(
                        node_name=name,
                        node_type=node.get("type", ""),
                        status="success",
                        start_ms=cursor,
                        duration_ms=duration,
                        retries=retries,
                        output=output,
                    )
                )
                cursor += duration
            started = base_time + timedelta(minutes=index)
            traces.append(
                Trace(
                    execution_id=f"{workflow_id}_exec_{index:03d}",
                    workflow_id=workflow_id,
                    workflow_version_id=version_id,
                    started_at=started.isoformat().replace("+00:00", "Z"),
                    status="success",
                    duration_ms=cursor,
                    cost_inr=float(llm_count) if matching else float(max(llm_count - 1, 0)),
                    node_runs=node_runs,
                    trigger_input=redact_data(
                        {
                            "resume_text": f"Synthetic candidate resume #{index}",
                            "email": f"candidate{index}@example.com",
                            "source": "synthetic",
                        }
                    ),
                    version_matches=matching,
                    has_node_outputs=True,
                )
            )
        return traces

    def get_traces(self, workflow_id: str, limit: int = 100) -> list[Trace]:
        """Return generated traces for a workflow (cached; deterministic)."""
        if workflow_id not in self._cache:
            workflow = self.workflow_source.get_workflow(workflow_id)
            traces = self._generate(workflow)
            self._cache[workflow_id] = traces
            for trace in traces:
                self._by_execution[trace.execution_id] = trace
        return self._cache[workflow_id][:limit]

    def list_executions(self, workflow_id: str, limit: int = 50) -> list[ExecutionMeta]:
        """List synthetic execution metadata."""
        return [
            ExecutionMeta(
                id=trace.execution_id,
                workflow_id=trace.workflow_id,
                status=trace.status,
                started_at=trace.started_at,
                duration_ms=trace.duration_ms,
            )
            for trace in self.get_traces(workflow_id, limit)
        ]

    def get_execution(self, execution_id: str) -> Trace:
        """Return one generated execution by id (populates cache if needed)."""
        if execution_id not in self._by_execution:
            for workflow_id in list(self._cache.keys()):
                self.get_traces(workflow_id)
            if execution_id not in self._by_execution:
                # try every workflow known to the source
                for meta in self.workflow_source.list_workflows():
                    self.get_traces(meta.id)
                    if execution_id in self._by_execution:
                        break
        if execution_id not in self._by_execution:
            from app.errors import NotFoundError

            raise NotFoundError(f"Execution '{execution_id}' not found")
        return self._by_execution[execution_id]


__all__ = ["SyntheticTraceSource", "node_names", "utc_now"]
