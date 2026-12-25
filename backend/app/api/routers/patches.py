from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.patch import ProposePatchResponse
from app.models.replay import PatchProposalRequest
from app.services import EntropyAIService

router = APIRouter(tags=["patches"])


@router.post("/patches/propose", response_model=ProposePatchResponse)
def propose_patch(
    request: PatchProposalRequest, service: EntropyAIService = Depends(get_service)
) -> ProposePatchResponse:
    """Generate a patch from an analysis (estimated results are labeled not tested)."""
    return service.propose_patch(request)
