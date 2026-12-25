from fastapi import APIRouter, BackgroundTasks, Depends

from app.api.deps import get_service
from app.models.replay import RepairRunRequest, RepairRunResponse
from app.services import EntropyAIService

router = APIRouter(tags=["repair"])


@router.post("/repair-runs", response_model=RepairRunResponse, status_code=201)
def start_repair_run(
    request: RepairRunRequest,
    background: BackgroundTasks,
    service: EntropyAIService = Depends(get_service),
) -> RepairRunResponse:
    """Start the propose -> replay -> repair -> held-out -> fairness pipeline."""
    run = service.start_repair_run(request)
    background.add_task(
        service.execute_repair_run, run.run_id, request.strategy, request.max_attempts
    )
    return run


@router.get("/repair-runs", response_model=list[RepairRunResponse])
def list_repair_runs(
    service: EntropyAIService = Depends(get_service),
) -> list[RepairRunResponse]:
    """List stored repair runs, oldest first."""
    return service.list_repair_runs()


@router.get("/repair-runs/{run_id}", response_model=RepairRunResponse)
def get_repair_run(
    run_id: str, service: EntropyAIService = Depends(get_service)
) -> RepairRunResponse:
    """Poll a repair run's attempts, held-out check and fairness summary."""
    return service.get_repair_run(run_id)
