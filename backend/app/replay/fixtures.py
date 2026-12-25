"""Fixture loading from data/fixtures (repair, heldout, fairness)."""

from __future__ import annotations

import json
from pathlib import Path

from app.config import Settings
from app.models.replay import Fixture


def _load_dir(directory: Path) -> list[Fixture]:
    if not directory.exists():
        return []
    fixtures: list[Fixture] = []
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        fixtures.append(Fixture.model_validate(payload))
    return fixtures


def load_repair_fixtures(settings: Settings) -> list[Fixture]:
    """Load the repair-set fixtures (seen by the self-repair loop)."""
    return _load_dir(settings.repair_dir)


def load_heldout_fixtures(settings: Settings) -> list[Fixture]:
    """Load the held-out fixtures (never fed back to the repair loop)."""
    return _load_dir(settings.heldout_dir)


def load_fixtures(settings: Settings) -> list[Fixture]:
    """Load repair-set fixtures followed by held-out fixtures."""
    return load_repair_fixtures(settings) + load_heldout_fixtures(settings)


def load_or_generate_fixtures(
    settings: Settings,
    workflow_id: str,
    workflow: dict,
    traces: list,
    trace_source: str = "synthetic",
) -> list[Fixture]:
    """Return repair + held-out fixtures for any workflow.

    The demo workflow uses the scripted fixture set in data/fixtures; every other workflow gets
    fixtures derived automatically from its executions and cached under data/fixtures/auto/.
    """
    from app.replay.generic import generate_auto_fixtures

    if workflow_id == "wf_recruitment":
        fixtures = load_fixtures(settings)
        if fixtures:
            return fixtures
    repair, heldout = generate_auto_fixtures(workflow, traces, trace_source)
    auto_dir = settings.fixtures_dir / "auto" / workflow_id
    for split, items in (("repair", repair), ("heldout", heldout)):
        directory = auto_dir / split
        if directory.exists():
            for old in directory.glob("*.json"):
                old.unlink()
        directory.mkdir(parents=True, exist_ok=True)
        for fixture in items:
            payload = fixture.model_dump()
            payload["split"] = "repair" if split == "repair" else "heldout"
            (directory / f"{fixture.id}.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
    return [
        fixture.model_copy(update={"split": "repair" if index < len(repair) else "heldout"})
        for index, fixture in enumerate(repair + heldout)
    ]
