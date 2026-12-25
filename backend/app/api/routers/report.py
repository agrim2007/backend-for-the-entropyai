from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.core import AuditEntry
from app.models.pr import ReportResponse
from app.services import EntropyAIService

router = APIRouter(tags=["report"])


@router.get("/report/{pr_id}", response_model=ReportResponse)
def get_report(pr_id: str, service: EntropyAIService = Depends(get_service)) -> ReportResponse:
    """Approval Report data plus printable one-page HTML."""
    return service.get_report(pr_id)


@router.get("/audit", response_model=list[AuditEntry])
def list_audit(
    workflow_id: str | None = None, service: EntropyAIService = Depends(get_service)
) -> list[AuditEntry]:
    """Return the append-only audit log."""
    return service.list_audit(workflow_id)
