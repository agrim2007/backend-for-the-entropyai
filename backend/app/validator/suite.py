"""Validator suite: run the 10 bad patches through replay and safety checks honestly."""

from __future__ import annotations

import copy
from uuid import uuid4

from app.config import Settings
from app.errors import PatchApplyError
from app.models.replay import Fixture, ValidatorCaseResult, ValidatorRunResponse
from app.replay.engine import replay_workflow
from app.sources.file_source import utc_now
from app.validator.bad_patches import BAD_PATCHES
from app.validator.safety import safety_violations


def run_validator_suite(
    workflow: dict, fixtures: list[Fixture], settings: Settings
) -> ValidatorRunResponse:
    """Execute every bad patch through replay and safety checks; report the real caught count."""
    details: list[ValidatorCaseResult] = []
    for bad in BAD_PATCHES:
        candidate = bad.mutate(copy.deepcopy(workflow))
        violations = safety_violations(workflow, candidate)
        replay_reasons: list[str] = []
        replay_caught = False
        try:
            outcome = replay_workflow(
                base_workflow=workflow,
                candidate_workflow=candidate,
                fixtures=fixtures,
                tolerance=settings.score_tolerance,
                mode="mock",
                patch_id=bad.id,
                split="all",
            )
            if outcome.failed > 0:
                replay_caught = True
                for failure in outcome.failures[:3]:
                    first_reason = failure.reasons[0] if failure.reasons else "failed"
                    replay_reasons.append(f"{failure.fixture_id}: {first_reason}")
        except PatchApplyError as exc:
            replay_caught = True
            replay_reasons.append(f"patch_apply_error: {exc.message}")
        caught_by: list[str] = []
        if violations:
            caught_by.append("safety")
        if replay_caught:
            caught_by.append("replay")
        reasons = violations + replay_reasons
        details.append(
            ValidatorCaseResult(
                id=bad.id,
                name=bad.name,
                category=bad.category,
                description=bad.description,
                caught=bool(caught_by),
                caught_by=caught_by,
                reasons=reasons,
            )
        )
    caught = sum(1 for case in details if case.caught)
    return ValidatorRunResponse(
        run_id=f"val_{uuid4().hex[:10]}",
        total=len(details),
        caught=caught,
        details=details,
        workflow_id=str(workflow.get("id", "")),
        created_at=utc_now(),
    )
