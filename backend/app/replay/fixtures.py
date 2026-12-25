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
