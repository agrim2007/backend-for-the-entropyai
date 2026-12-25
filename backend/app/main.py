"""FastAPI application entrypoint. Run: uvicorn app.main:app --reload --port 8000"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routers import (
    analysis,
    apply,
    connect,
    patches,
    pull_requests,
    repair,
    replay,
    report,
    sandbox,
    validator,
    workflows,
)
from app.config import ROOT_DIR, Settings, load_settings
from app.errors import AppError
from app.services import EntropyAIService


def create_app(settings: Settings | None = None, service: EntropyAIService | None = None) -> FastAPI:
    """Create the FastAPI app with settings, CORS and one error envelope."""
    settings = settings or load_settings()
    app = FastAPI(title="EntropyAI API", version="0.1.0")
    app.state.settings = settings
    app.state.service = service or EntropyAIService(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    for router in (
        connect.router,
        workflows.router,
        analysis.router,
        patches.router,
        sandbox.router,
        replay.router,
        repair.router,
        validator.router,
        pull_requests.router,
        apply.router,
        report.router,
    ):
        app.include_router(router, prefix="/api")

    frontend_index = ROOT_DIR / "frontend" / "index.html"

    @app.get("/", include_in_schema=False)
    async def root():
        if frontend_index.exists():
            return FileResponse(frontend_index, media_type="text/html")
        return RedirectResponse(url="/docs")

    @app.get("/api", include_in_schema=False)
    async def api_index() -> dict:
        return {
            "name": "EntropyAI API",
            "docs": "/docs",
            "health": "/api/health",
            "workflows": "/api/workflows",
            "analyze": "POST /api/analyze",
        }

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request",
                    "details": {"errors": exc.errors()},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "INTERNAL_ERROR"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail), "details": {}}},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Unexpected server error",
                    "details": {"type": type(exc).__name__},
                }
            },
        )

    return app


def __getattr__(name: str):
    if name == "app":
        return create_app()
    raise AttributeError(name)
