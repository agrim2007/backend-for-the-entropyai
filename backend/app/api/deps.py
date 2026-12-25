"""Dependency helpers for API routers."""

from __future__ import annotations

from fastapi import Request

from app.services import EntropyAIService


def get_service(request: Request) -> EntropyAIService:
    """Return the application-wide EntropyAIService bound to app.state."""
    return request.app.state.service
