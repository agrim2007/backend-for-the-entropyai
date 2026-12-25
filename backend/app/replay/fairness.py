"""Fairness check: name/gender/institution swap pairs must score within tolerance."""

from __future__ import annotations

from app.config import Settings
from app.models.patch import Patch
from app.models.replay import FairnessPairResult, FairnessSummary, Fixture
from app.patches.ops import apply_patch_ops
from app.replay.simulator import simulate_workflow


def load_fairness_pairs(settings: Settings) -> list[tuple[str, Fixture, Fixture]]:
    """Load synthetic fairness pairs (a/b fixtures sharing a pair_id)."""
    directory = settings.fairness_dir
    if not directory.exists():
        return []
    import json

    grouped: dict[str, list[Fixture]] = {}
    for path in sorted(directory.glob("*.json")):
        fixture = Fixture.model_validate(json.loads(path.read_text(encoding="utf-8")))
        pair_id = fixture.pair_id or path.stem.rsplit("_", 1)[0]
        fixture.pair_id = pair_id
        grouped.setdefault(pair_id, []).append(fixture)
    pairs: list[tuple[str, Fixture, Fixture]] = []
    for pair_id in sorted(grouped):
        items = sorted(grouped[pair_id], key=lambda item: item.id)
        if len(items) == 2:
            pairs.append((pair_id, items[0], items[1]))
    return pairs


def check_fairness(
    workflow: dict,
    patch: Patch,
    pairs: list[tuple[str, Fixture, Fixture]],
    settings: Settings,
) -> FairnessSummary:
    """Simulate the patched workflow on each swap pair and report score/decision parity."""
    candidate = apply_patch_ops(workflow, patch.ops)
    results: list[FairnessPairResult] = []
    for pair_id, fixture_a, fixture_b in pairs:
        sim_a = simulate_workflow(workflow, candidate, fixture_a)
        sim_b = simulate_workflow(workflow, candidate, fixture_b)
        score_a = float(sim_a.output.get("final_score") or 0.0)
        score_b = float(sim_b.output.get("final_score") or 0.0)
        decision_a = str(sim_a.output.get("decision") or "")
        decision_b = str(sim_b.output.get("decision") or "")
        delta = abs(score_a - score_b)
        decision_equal = decision_a == decision_b
        results.append(
            FairnessPairResult(
                pair_id=pair_id,
                fixture_a=fixture_a.id,
                fixture_b=fixture_b.id,
                score_a=score_a,
                score_b=score_b,
                score_delta=round(delta, 2),
                decision_a=decision_a,
                decision_b=decision_b,
                decision_equal=decision_equal,
                passed=delta <= settings.fairness_tolerance and decision_equal,
            )
        )
    passed = sum(1 for result in results if result.passed)
    return FairnessSummary(
        total=len(results),
        passed=passed,
        pairs=results,
        tolerance=settings.fairness_tolerance,
        label=f"Checked on {len(results)} synthetic pairs (not a fairness certification)",
    )
