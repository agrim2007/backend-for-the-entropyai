from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.core import WorkflowMeta
from app.services import EntropyAIService

router = APIRouter(tags=["workflows"])


@router.get("/workflows", response_model=list[WorkflowMeta])
def list_workflows(service: EntropyAIService = Depends(get_service)) -> list[WorkflowMeta]:
    """List workflows from the configured source."""
    return service.list_workflows()
