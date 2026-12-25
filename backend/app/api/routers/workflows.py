from fastapi import APIRouter, Body, Depends

from app.api.deps import get_service
from app.models.core import WorkflowDetailResponse, WorkflowMeta
from app.services import EntropyAIService

router = APIRouter(tags=["workflows"])


@router.get("/workflows", response_model=list[WorkflowMeta])
def list_workflows(service: EntropyAIService = Depends(get_service)) -> list[WorkflowMeta]:
    """List workflows from the configured source."""
    return service.list_workflows()


@router.post("/workflows/import", response_model=WorkflowMeta, status_code=201)
def import_workflow(
    body: dict = Body(...), service: EntropyAIService = Depends(get_service)
) -> WorkflowMeta:
    """Upload an n8n workflow JSON (paste the exported JSON object as the request body)."""
    return service.import_workflow(body)


@router.get("/workflows/{workflow_id}", response_model=WorkflowDetailResponse)
def get_workflow_detail(
    workflow_id: str, service: EntropyAIService = Depends(get_service)
) -> WorkflowDetailResponse:
    """Return the redacted graph, scope, findings and Debt Score for one workflow."""
    return service.get_workflow_detail(workflow_id)
