from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.pr import SandboxEstimate, SandboxRequest
from app.services import EntropyAIService

router = APIRouter(tags=["sandbox"])


@router.post("/sandbox/estimate", response_model=SandboxEstimate)
def sandbox_estimate(
    request: SandboxRequest, service: EntropyAIService = Depends(get_service)
) -> SandboxEstimate:
    """Formula-only what-if estimate, labeled Estimated, not tested."""
    return service.sandbox_estimate(request)
