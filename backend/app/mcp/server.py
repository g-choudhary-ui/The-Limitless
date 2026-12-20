import json
import logging
import os
import sys
from typing import Any, Literal
import uuid

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    get_dkt_estimator,
    get_optional_llm_client,
    get_rag_embedder,
    get_tool_registry,
    get_vector_manager,
)
from app.core.config import get_settings
from app.core.exceptions import LimitlessDomainError
from app.db.session import SessionLocal
from app.models.user import User
from app.schemas.learning import SkillOut
from app.services import learning_service, planner_service
from app.tools.base import ToolExecutionContext

logger = logging.getLogger(__name__)


def _configure_stdio_hygiene() -> None:
    """Keep stdout strictly reserved for newline-delimited JSON-RPC 2.0 frames."""
    os.environ.setdefault("TQDM_DISABLE", "1")
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )


_configure_stdio_hygiene()

mcp = MCPServer("limitless-ai")


def _resolve_mcp_user_id(db: Session) -> uuid.UUID:
    """Resolve authenticated student identity solely from trusted server-side env/config."""
    settings = get_settings()
    raw_user_id = os.environ.get("LIMITLESS_MCP_USER_ID", "").strip() or settings.LIMITLESS_MCP_USER_ID.strip()
    raw_email = os.environ.get("LIMITLESS_MCP_USER_EMAIL", "").strip() or settings.LIMITLESS_MCP_USER_EMAIL.strip()

    user: User | None = None
    if raw_user_id:
        try:
            parsed_id = uuid.UUID(raw_user_id)
        except ValueError as exc:
            raise ValueError(f"Invalid LIMITLESS_MCP_USER_ID '{raw_user_id}'.") from exc
        user = db.get(User, parsed_id)
    elif raw_email:
        user = db.scalar(select(User).where(User.email == raw_email.lower()))
    else:
        raise ValueError(
            "MCP student identity is not configured. Set LIMITLESS_MCP_USER_ID or LIMITLESS_MCP_USER_EMAIL."
        )

    if user is None or not user.is_active:
        raise ValueError("Configured MCP student user was not found or is inactive.")
    return user.id


def _dispatch_limitless_tool(
    tool_name: str,
    raw_args: dict[str, Any] | None = None,
) -> Any:
    """Execute a registered Limitless tool inside a fresh scoped DB session."""
    db = SessionLocal()
    try:
        try:
            user_id = _resolve_mcp_user_id(db)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        settings = get_settings()
        ctx = ToolExecutionContext(
            db=db,
            user_id=user_id,
            dkt_estimator=get_dkt_estimator(),
            rag_embedder=get_rag_embedder(),
            vector_manager=get_vector_manager(),
            llm_client=get_optional_llm_client(settings),
        )
        result = get_tool_registry().dispatch(ctx, tool_name, raw_args or {})
        if not result.success:
            raise ToolError(result.error or f"Tool '{tool_name}' failed.")
        return result.data
    finally:
        db.close()


@mcp.tool()
def get_learning_path() -> dict[str, Any]:
    """Fetch the authenticated student's 6-stage learning cycle progress and skill states."""
    return _dispatch_limitless_tool("get_learning_path")


@mcp.tool()
def get_revision_plan(limit: int = 4) -> dict[str, Any]:
    """Compute DKT mastery and Ebbinghaus spaced-repetition revision priorities."""
    return _dispatch_limitless_tool("get_revision_plan", {"limit": limit})


@mcp.tool()
def get_skills_radar() -> dict[str, Any]:
    """Inspect demonstrated vs. required mastery across curriculum skills and active gaps."""
    return _dispatch_limitless_tool("get_skills_radar")


@mcp.tool()
def search_study_materials(question: str, top_k: int = 3) -> dict[str, Any]:
    """Search the student's uploaded study notes via RAG and return grounded answers with citations."""
    return _dispatch_limitless_tool(
        "search_study_materials",
        {"question": question, "top_k": top_k},
    )


@mcp.tool()
def create_study_task(
    title: str,
    duration_minutes: int,
    skill_id: str | None = None,
    goal_label: str = "Study Plan",
) -> dict[str, Any]:
    """Schedule a study task in the student's planner and persist it to PostgreSQL."""
    return _dispatch_limitless_tool(
        "create_study_task",
        {
            "title": title,
            "duration_minutes": duration_minutes,
            "skill_id": skill_id,
            "goal_label": goal_label,
        },
    )


@mcp.tool()
def list_study_tasks(
    status_filter: Literal["pending", "completed", "missed", "rescheduled"] | None = None,
) -> dict[str, Any]:
    """List the student's scheduled study tasks, optionally filtered by status."""
    tasks = _dispatch_limitless_tool(
        "list_study_tasks",
        {"status_filter": status_filter},
    )
    return {"tasks": tasks, "count": len(tasks)}


@mcp.resource("limitless://curriculum/skills", mime_type="application/json")
def curriculum_skills_resource() -> str:
    """Read-only JSON catalog of Limitless curriculum skills in PostgreSQL."""
    db = SessionLocal()
    try:
        skills = learning_service.list_skills(db)
        payload = [SkillOut.model_validate(skill).model_dump(mode="json") for skill in skills]
        return json.dumps(payload, indent=2)
    finally:
        db.close()


@mcp.resource("limitless://student/summary", mime_type="application/json")
def student_summary_resource() -> str:
    """Read-only JSON summary of the resolved student's profile, cycle stage, and task stats."""
    db = SessionLocal()
    try:
        try:
            user_id = _resolve_mcp_user_id(db)
            user = db.get(User, user_id)
            profile = planner_service.get_profile(db, user_id)
            learning_path = learning_service.get_learning_path(db, user_id)
            tasks = planner_service.list_tasks(db, user_id)
        except (ValueError, LimitlessDomainError) as exc:
            raise ResourceError(str(exc)) from exc

        assessed_count = sum(1 for state in learning_path.skill_states if state.evidence_count > 0)
        summary = {
            "full_name": user.full_name if user is not None else "Student",
            "current_cycle_stage": profile.current_cycle_stage,
            "preferred_format": profile.preferred_format,
            "daily_study_hours": profile.daily_study_hours,
            "goals": profile.goals,
            "assessed_skills_count": assessed_count,
            "task_stats": {
                "total": len(tasks),
                "pending": sum(1 for t in tasks if t.status == "pending"),
                "completed": sum(1 for t in tasks if t.status == "completed"),
            },
        }
        return json.dumps(summary, indent=2)
    finally:
        db.close()


@mcp.prompt()
def study_coaching_review(goal: str = "Algorithms mastery") -> str:
    """Guided coaching blueprint combining Limitless diagnostics, revision priorities, and planning."""
    return (
        f"You are coaching a Limitless AI student toward their goal: '{goal}'.\n"
        "Follow this sequence strictly using Limitless MCP primitives:\n"
        "1. Read `limitless://student/summary` and `limitless://curriculum/skills` for baseline context.\n"
        "2. Call `get_skills_radar` and `get_revision_plan` to identify active misconception gaps "
        "and Ebbinghaus retention decay.\n"
        "3. If the student uploaded notes for a weak topic, call `search_study_materials` to ground "
        "your explanation with exact citations.\n"
        "4. Propose 1–2 targeted study blocks using `create_study_task` (respecting 1..480 minutes) "
        "matched to the student's highest-retention study format.\n"
        "Never invent progress or mastery numbers not returned by Limitless tools."
    )


if __name__ == "__main__":
    _configure_stdio_hygiene()
    mcp.run(transport="stdio")
