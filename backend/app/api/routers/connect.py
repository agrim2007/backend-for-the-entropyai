from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.core import ConnectResponse
from app.services import EntropyAIService

router = APIRouter(tags=["connect"])


@router.get("/health")
def health() -> dict:
    """Liveness probe."""
    return {"status": "ok"}


@router.post("/connect", response_model=ConnectResponse)
def connect(service: EntropyAIService = Depends(get_service)) -> ConnectResponse:
    """Test the configured workflow source and report the active modes."""
    return service.connect()


@router.get("/connect", response_model=ConnectResponse)
def get_connect(service: EntropyAIService = Depends(get_service)) -> ConnectResponse:
    """Read-only variant of /connect used by the UI to show the mode badge."""
    return service.connect()
