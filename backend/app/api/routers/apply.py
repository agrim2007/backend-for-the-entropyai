from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.pr import ApplyResult
from app.models.replay import ApplyRequest
from app.services import EntropyAIService

router = APIRouter(tags=["apply"])


@router.post("/apply", response_model=ApplyResult)
def apply_patch(
    request: ApplyRequest, service: EntropyAIService = Depends(get_service)
) -> ApplyResult:
    """Apply an approved patch through the gated Applier (requires approval_id)."""
    return service.apply_patch(request.approval_id, request.mode, request.actor)
