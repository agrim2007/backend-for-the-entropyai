from fastapi import APIRouter, BackgroundTasks, Depends

from app.api.deps import get_service
from app.models.replay import ReplayRequest, ReplayRunResponse
from app.services import EntropyAIService

router = APIRouter(tags=["replay"])


@router.post("/replay-runs", response_model=ReplayRunResponse, status_code=201)
def start_replay_run(
    request: ReplayRequest,
    background: BackgroundTasks,
    service: EntropyAIService = Depends(get_service),
) -> ReplayRunResponse:
    """Start a replay run; returns run_id immediately and executes in the background."""
    run = service.start_replay_run(request.patch_id, request.split, request.mode)
    background.add_task(service.execute_replay_run, run.run_id)
    return run


@router.get("/replay-runs/{run_id}", response_model=ReplayRunResponse)
def get_replay_run(
    run_id: str, service: EntropyAIService = Depends(get_service)
) -> ReplayRunResponse:
    """Poll a replay run's progress and results."""
    return service.get_replay_run(run_id)
