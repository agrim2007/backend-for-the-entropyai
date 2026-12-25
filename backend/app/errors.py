"""Typed application errors mapped to one JSON error shape by the API layer."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base error carrying an API error code, message, details and HTTP status."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500
    default_message: str = "Unexpected error"

    def __init__(self, message: str | None = None, details: dict[str, Any] | None = None) -> None:
        self.message = message or self.default_message
        self.details = details or {}
        super().__init__(self.message)

    def to_payload(self) -> dict[str, Any]:
        """Return the shared error envelope used by every API error response."""
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


class OutOfScopeError(AppError):
    code = "OUT_OF_SCOPE"
    http_status = 422
    default_message = "Workflow has loops/cycles and is out of scope; no patches proposed"


class StaleWorkflowError(AppError):
    code = "STALE_WORKFLOW"
    http_status = 409
    default_message = "Workflow changed after analysis; re-analyze"


class ApprovalRequiredError(AppError):
    code = "APPROVAL_REQUIRED"
    http_status = 403
    default_message = "A human approval record is required before applying a patch"


class VerificationMismatchError(AppError):
    code = "VERIFICATION_MISMATCH"
    http_status = 409
    default_message = "Write verification failed; the change was rolled back"


class SourceUnavailableError(AppError):
    code = "SOURCE_UNAVAILABLE"
    http_status = 503
    default_message = "Workflow or trace source is unavailable"


class ValidationError(AppError):
    code = "VALIDATION_ERROR"
    http_status = 400
    default_message = "Invalid request"


class NotFoundError(AppError):
    code = "NOT_FOUND"
    http_status = 404
    default_message = "Resource not found"


class PatchApplyError(ValidationError):
    default_message = "Patch could not be applied to the workflow"
