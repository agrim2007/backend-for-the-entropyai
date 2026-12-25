from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_service
from app.models.pr import ApprovalModel, PullRequestModel
from app.models.replay import ApprovalRequest, RejectRequest
from app.services import EntropyAIService

router = APIRouter(tags=["pull-requests"])


class CreatePullRequestBody(BaseModel):
    workflow_id: str
    repair_run_id: str


class VerifyRequestBody(BaseModel):
    actor: str = "human"


@router.post("/pull-requests", response_model=PullRequestModel, status_code=201)
def create_pull_request(
    body: CreatePullRequestBody, service: EntropyAIService = Depends(get_service)
) -> PullRequestModel:
    """Build a Workflow Pull Request from a passing repair run."""
    return service.create_pull_request(body.workflow_id, body.repair_run_id)


@router.get("/pull-requests", response_model=list[PullRequestModel])
def list_pull_requests(service: EntropyAIService = Depends(get_service)) -> list[PullRequestModel]:
    """List Workflow Pull Requests."""
    return service.list_pull_requests()


@router.get("/pull-requests/{pr_id}", response_model=PullRequestModel)
def get_pull_request(
    pr_id: str, service: EntropyAIService = Depends(get_service)
) -> PullRequestModel:
    """Fetch one Workflow Pull Request."""
    return service.get_pull_request(pr_id)


@router.post("/pull-requests/{pr_id}/approve", response_model=ApprovalModel)
def approve_pull_request(
    pr_id: str, request: ApprovalRequest, service: EntropyAIService = Depends(get_service)
) -> ApprovalModel:
    """Record the human approval (requires passing replay and a validator run)."""
    return service.approve_pull_request(pr_id, request)


class RollbackRequest(BaseModel):
    actor: str = "human"


@router.post("/pull-requests/{pr_id}/verify")
def verify_pull_request(
    pr_id: str,
    body: VerifyRequestBody | None = None,
    service: EntropyAIService = Depends(get_service),
) -> dict:
    """Re-fetch the applied copy and compare its hash against the recorded after_hash."""
    return service.verify_applied(pr_id, actor=(body.actor if body else "human"))


@router.post("/pull-requests/{pr_id}/rollback")
def rollback_pull_request(
    pr_id: str,
    request: RollbackRequest | None = None,
    service: EntropyAIService = Depends(get_service),
) -> dict:
    """Roll back an applied pull request (remove Mode A copy / restore Mode B backup)."""
    actor = request.actor if request else "human"
    return service.rollback_pull_request(pr_id, actor)


@router.post("/pull-requests/{pr_id}/reject", response_model=PullRequestModel)
def reject_pull_request(
    pr_id: str, request: RejectRequest, service: EntropyAIService = Depends(get_service)
) -> PullRequestModel:
    """Reject a Workflow Pull Request."""
    return service.reject_pull_request(pr_id, request.reason, request.rejected_by)
