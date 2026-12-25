from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_service
from app.models.replay import ValidatorRunResponse
from app.services import EntropyAIService

router = APIRouter(tags=["validator"])


class ValidatorRequest(BaseModel):
    workflow_id: str = "wf_recruitment"


@router.post("/validator-runs", response_model=ValidatorRunResponse)
def run_validator(
    request: ValidatorRequest | None = None, service: EntropyAIService = Depends(get_service)
) -> ValidatorRunResponse:
    """Run the 10 bad-patch suite and report the real caught/10."""
    workflow_id = request.workflow_id if request else "wf_recruitment"
    return service.run_validator(workflow_id)


@router.get("/validator-runs/{run_id}", response_model=ValidatorRunResponse)
def get_validator_run(
    run_id: str, service: EntropyAIService = Depends(get_service)
) -> ValidatorRunResponse:
    """Fetch a stored validator run."""
    return service.get_validator_run(run_id)
