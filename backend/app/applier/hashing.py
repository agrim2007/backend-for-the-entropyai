"""Canonical hashing for verify-after-write (server-generated fields are ignored)."""

from __future__ import annotations

import copy
import hashlib
import json

from app.graph import version_marker

SERVER_FIELDS = {"id", "createdAt", "updatedAt", "versionId"}


def canonical_payload(workflow: dict) -> dict:
    """Strip server-generated fields and return the canonical content used for hashing."""
    cleaned = copy.deepcopy(workflow)
    for field in SERVER_FIELDS:
        cleaned.pop(field, None)
    return cleaned


def canonical_hash(workflow: dict) -> str:
    """SHA-256 hash of the canonical JSON (sorted keys, server fields ignored)."""
    payload = json.dumps(canonical_payload(workflow), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def expected_patched_hash(expected: dict) -> str:
    """Hash of the expected patched workflow for verify-after-write."""
    return canonical_hash(expected)


def version_of(workflow: dict) -> str:
    """Return the version marker used for stale-workflow detection."""
    return version_marker(workflow)
