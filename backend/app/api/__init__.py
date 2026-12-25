"""FastAPI routers package. Routers are thin: validate, call a service, return."""

from app.api.deps import get_service

__all__ = ["get_service"]
