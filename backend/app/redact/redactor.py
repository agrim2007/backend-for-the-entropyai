"""Redactor: produce analysis-only copies with secrets and PII removed."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "***REDACTED***"

_SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "apikey",
    "api_key",
    "authorization",
    "credentials",
    "credential",
    "private_key",
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), REDACTED),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s\"',}]+"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), REDACTED),
    (re.compile(r"\bghp_[A-Za-z0-9]{16,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"[A-Za-z0-9+/]{40,}={0,2}"), REDACTED),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), REDACTED),
    (re.compile(r"\+\d{1,3}[\s-]?\d{3,5}[\s-]?\d{3,5}[\s-]?\d{3,5}"), REDACTED),
    (re.compile(r"(?<!\d)\d{5}[\s-]\d{5}(?!\d)"), REDACTED),
    (re.compile(r"(?<!\d)\d{10}(?!\d)"), REDACTED),
]

_KEY_PATTERN = re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization)\s*[:=]\s*\S+")


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().replace("-", "_")
    compact = lowered.replace("_", "")
    return any(part.replace("_", "") in compact for part in _SENSITIVE_KEY_PARTS)


def redact_text(text: str) -> str:
    """Redact secret patterns and PII (emails, phone numbers) in one string."""
    out = text
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_data(data: Any) -> Any:
    """Recursively redact dict keys, strings, lists and nested structures."""
    if isinstance(data, dict):
        redacted: dict[str, Any] = {}
        for key, value in data.items():
            if isinstance(key, str) and _is_sensitive_key(key) and not isinstance(value, (dict, list)):
                redacted[key] = REDACTED
            elif isinstance(key, str) and _is_sensitive_key(key):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_data(value)
        return redacted
    if isinstance(data, list):
        return [redact_data(item) for item in data]
    if isinstance(data, tuple):
        return tuple(redact_data(item) for item in data)
    if isinstance(data, str):
        return redact_text(data)
    return data


def contains_redaction_marker(data: Any) -> bool:
    """Return True if any string inside data contains the redaction marker."""
    if isinstance(data, dict):
        return any(contains_redaction_marker(v) for v in data.values())
    if isinstance(data, (list, tuple)):
        return any(contains_redaction_marker(v) for v in data)
    if isinstance(data, str):
        return REDACTED in data
    return False


class Redactor:
    """Class-style wrapper around the redaction helpers."""

    marker = REDACTED

    def redact(self, data: Any) -> Any:
        """Return a redacted deep copy of any JSON-like structure."""
        return redact_data(data)

    def redact_text(self, text: str) -> str:
        """Return a redacted copy of a string."""
        return redact_text(text)

    def contains_marker(self, data: Any) -> bool:
        """Return True when a redaction marker is present."""
        return contains_redaction_marker(data)
