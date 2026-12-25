"""One-page Approval Report data and printable HTML (honest wording)."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from app.models.pr import PullRequestModel


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _rule_of_three(total: int) -> float:
    return round(min(1.0, 3.0 / total) * 100) if total > 0 else 100.0


def build_report(pr: PullRequestModel, generated_at: str | None = None) -> dict:
    """Build the Approval Report data structure for a pull request."""
    repair = pr.replay_summary
    heldout = pr.heldout_summary
    total = repair.total + heldout.total
    failures = repair.failed + heldout.failed
    if failures == 0:
        replay_sentence = (
            f"Tested on {total} fixtures ({repair.total} repair, {heldout.total} held-out): "
            "no failures observed."
        )
    else:
        replay_sentence = (
            f"Tested on {total} fixtures ({repair.total} repair, {heldout.total} held-out): "
            f"{failures} failure(s) observed."
        )
    bound = _rule_of_three(total)
    report = {
        "pr_id": pr.pr_id,
        "workflow_id": pr.workflow_id,
        "workflow_name": pr.workflow_name,
        "status": pr.status,
        "generated_at": generated_at or _now(),
        "patch": {
            "patch_id": pr.patch.patch_id,
            "type": pr.patch.type,
            "base_version": pr.patch.base_version,
            "description": pr.patch.description,
            "ops": [op.model_dump(by_alias=True, exclude_none=True) for op in pr.patch.ops],
            "risks": pr.risks or pr.patch.risks,
        },
        "metrics": {
            "before": pr.metrics_before,
            "after": pr.metrics_after,
        },
        "scores": {
            "before": pr.score_before.model_dump(),
            "after": pr.score_after.model_dump(),
        },
        "replay": {
            "repair": repair.model_dump(exclude={"results"}),
            "heldout": heldout.model_dump(exclude={"results"}),
            "sentence": replay_sentence,
            "confidence_note": (
                f"With N={total} the true failure rate could still be up to about {bound}% at 95% "
                "confidence (rule of three)."
            ),
            "attempts": [
                {
                    "attempt": attempt.get("attempt"),
                    "repair_passed": attempt.get("repair_passed"),
                    "repair_total": attempt.get("repair_total"),
                    "heldout_passed": attempt.get("heldout_passed"),
                    "heldout_total": attempt.get("heldout_total"),
                    "outcome": attempt.get("outcome"),
                    "failures": [
                        {"fixture_id": f.get("fixture_id"), "reasons": f.get("reasons")}
                        for f in attempt.get("failures", [])
                    ],
                }
                for attempt in pr.repair_attempts
            ],
        },
        "fairness": pr.fairness.model_dump() if pr.fairness else None,
        "validator": {
            "caught": pr.validator_caught,
            "total": pr.validator_total,
            "sentence": (
                f"Validator caught {pr.validator_caught}/{pr.validator_total} deliberately bad patches."
                if pr.validator_caught is not None
                else "Validator suite has not been run."
            ),
        },
        "honesty": [
            "Equivalence of LLM outputs is sampled, not proven.",
            "Debt Score weights are heuristic defaults, not empirically validated.",
            "Fixture results are labeled real or synthetic in the fixture set.",
            "The default write mode creates an inactive copy and never activates a workflow.",
        ],
    }
    return report


def _metrics_row(label: str, before: object, after: object) -> str:
    return (
        f"<tr><td>{html.escape(label)}</td><td>{html.escape(str(before))}</td>"
        f"<td>{html.escape(str(after))}</td></tr>"
    )


def render_report_html(report: dict) -> str:
    """Render the report as a one-page printable HTML document."""
    before = report["metrics"]["before"]
    after = report["metrics"]["after"]
    e = html.escape
    rows = [
        _metrics_row("LLM calls per run", before.get("llm_calls"), after.get("llm_calls")),
        _metrics_row(
            "Cost per run (INR)", before.get("cost_per_run"), after.get("cost_per_run")
        ),
        _metrics_row(
            "Monthly cost at 1,000 runs (INR)",
            before.get("monthly_cost"),
            after.get("monthly_cost"),
        ),
        _metrics_row("Debt Score", before.get("score"), after.get("score")),
        _metrics_row("Nodes", before.get("nodes"), after.get("nodes")),
        _metrics_row("Hidden references", before.get("hidden_refs"), after.get("hidden_refs")),
    ]
    ops_rows = "".join(
        f"<tr><td>{e(op.get('op', ''))}</td><td>{e(str({k: v for k, v in op.items() if k != 'op'}))}</td></tr>"
        for op in report["patch"]["ops"]
    )
    attempts = report["replay"]["attempts"]
    attempts_html = "".join(
        f"<li>Attempt {a.get('attempt')}: repair {a.get('repair_passed')}/{a.get('repair_total')}"
        + (
            f", held-out {a.get('heldout_passed')}/{a.get('heldout_total')}"
            if a.get("heldout_passed") is not None
            else ""
        )
        + f" - {e(str(a.get('outcome')))}</li>"
        for a in attempts
    )
    fairness = report.get("fairness") or {}
    fairness_line = (
        f"Fairness: {fairness.get('passed')}/{fairness.get('total')} pairs within "
        f"+/-{fairness.get('tolerance')} (label: {e(str(fairness.get('label')))})."
        if fairness
        else "Fairness: not checked."
    )
    honesty = "".join(f"<li>{e(item)}</li>" for item in report["honesty"])
    risks = "".join(f"<li>{e(item)}</li>" for item in report["patch"]["risks"])
    title = f"EntropyAI Approval Report - {report['workflow_name']}"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{e(title)}</title>
<style>
  body {{ font-family: Arial, Helvetica, sans-serif; color: #1b1b1b; margin: 24px; font-size: 12px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px 0; }}
  h2 {{ font-size: 14px; margin: 14px 0 6px 0; border-bottom: 1px solid #ccc; padding-bottom: 2px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 4px 0; }}
  th, td {{ border: 1px solid #d5d5d5; padding: 4px 6px; text-align: left; vertical-align: top; }}
  .muted {{ color: #555; }}
  .label {{ display: inline-block; background: #fff3cd; border: 1px solid #e0c200; padding: 2px 6px; border-radius: 3px; }}
  @media print {{ body {{ margin: 10mm; }} @page {{ size: A4; margin: 10mm; }} }}
</style>
</head>
<body>
<h1>{e(title)}</h1>
<div class="muted">PR {e(report['pr_id'])} &middot; status {e(report['status'])} &middot; generated {e(report['generated_at'])}</div>

<h2>Change</h2>
<table>
  <tr><th>Operation</th><th>Details</th></tr>
  {ops_rows or '<tr><td colspan="2">No operations</td></tr>'}
</table>
<div>Risks:</div>
<ul>{risks}</ul>

<h2>Before / After</h2>
<table>
  <tr><th>Metric</th><th>Before</th><th>After (Estimated, not tested)</th></tr>
  {''.join(rows)}
</table>

<h2>Replay evidence</h2>
<p>{e(report['replay']['sentence'])}</p>
<p>{e(report['replay']['confidence_note'])}</p>
<ul>{attempts_html}</ul>
<p>{e(fairness_line)}</p>

<h2>Validator</h2>
<p>{e(report['validator']['sentence'])}</p>

<h2>Honest limits</h2>
<ul>{honesty}</ul>
</body>
</html>"""
