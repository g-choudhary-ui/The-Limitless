from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.exceptions import (
    DuplicateResourceError,
    InvalidSubmissionError,
    LLMServiceError,
    ResourceNotFoundError,
    WorkflowConflictError,
)
from app.db.seed import seed_curriculum
from app.db.session import SessionLocal, engine


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db = SessionLocal()
    try:
        seed_curriculum(db)
    finally:
        db.close()
    yield
    engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()

    application = FastAPI(
        title=settings.APP_NAME,
        description="Backend for Limitless AI 2.0: Adaptive Learning & Cognitive Growth Platform",
        version="2.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(ResourceNotFoundError)
    async def handle_not_found(_request: Request, exc: ResourceNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @application.exception_handler(InvalidSubmissionError)
    async def handle_invalid_submission(
        _request: Request, exc: InvalidSubmissionError
    ) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @application.exception_handler(DuplicateResourceError)
    async def handle_duplicate(_request: Request, exc: DuplicateResourceError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(WorkflowConflictError)
    async def handle_workflow_conflict(
        _request: Request, exc: WorkflowConflictError
    ) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(LLMServiceError)
    async def handle_llm_error(_request: Request, exc: LLMServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    application.include_router(api_v1_router, prefix="/api/v1")
    return application


app = create_app()
