from fastapi import APIRouter

from app.api.v1 import ai, analytics, assistant, auth, learn, planner, profile, rag, workflows
from app.core.config import get_settings
from app.db.session import check_db_connection
from app.schemas.profile import HealthOut

api_v1_router = APIRouter()


@api_v1_router.get("/health", response_model=HealthOut, tags=["Health"])
def health_check() -> HealthOut:
    settings = get_settings()
    db_ok = check_db_connection()
    return HealthOut(
        status="healthy" if db_ok else "degraded",
        platform=settings.APP_NAME,
        environment=settings.ENVIRONMENT,
        database_connected=db_ok,
        llm_configured=bool(settings.GEMINI_API_KEY.strip()),
    )


api_v1_router.include_router(auth.router)
api_v1_router.include_router(profile.router)
api_v1_router.include_router(learn.router)
api_v1_router.include_router(planner.router)
api_v1_router.include_router(analytics.router)
api_v1_router.include_router(ai.router)
api_v1_router.include_router(rag.router)
api_v1_router.include_router(assistant.router)
api_v1_router.include_router(workflows.router)
