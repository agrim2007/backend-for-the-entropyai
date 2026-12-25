from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.models.core import AnalysisResponse
from app.models.replay import AnalyzeRequest
from app.services import EntropyAIService

router = APIRouter(tags=["analysis"])


@router.post("/analyze", response_model=AnalysisResponse)
def analyze(
    request: AnalyzeRequest, service: EntropyAIService = Depends(get_service)
) -> AnalysisResponse:
    """Analyze a workflow: graph, findings and Debt Score (or OUT_OF_SCOPE)."""
    return service.analyze(request)


@router.get("/analysis/{analysis_id}", response_model=AnalysisResponse)
def get_analysis(
    analysis_id: str, service: EntropyAIService = Depends(get_service)
) -> AnalysisResponse:
    """Fetch a stored analysis."""
    return service.get_analysis(analysis_id)
