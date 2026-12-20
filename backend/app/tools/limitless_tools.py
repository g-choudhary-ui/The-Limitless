from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rag import pipeline as rag_pipeline
from app.schemas.planner import TaskCreate, TaskOut
from app.services import analytics_service, learning_service, planner_service
from app.tools.base import ToolDefinition, ToolExecutionContext, ToolRegistry


class EmptyArgs(BaseModel):
    """Schema for read-only tools that take zero LLM arguments."""

    model_config = ConfigDict(extra="forbid")


class GetRevisionPlanArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(
        default=4,
        ge=1,
        le=10,
        description="Maximum number of top-priority revision skills to return.",
    )


class SearchStudyMaterialsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Study question or concept to look up in the student's uploaded materials.",
    )
    top_k: int = Field(
        default=3,
        ge=1,
        le=6,
        description="Maximum number of relevant passages to retrieve from uploaded materials.",
    )


class CreateStudyTaskArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(
        ...,
        min_length=2,
        max_length=255,
        description="Concrete title of the study task to schedule.",
    )
    duration_minutes: int = Field(
        ...,
        gt=0,
        le=480,
        description="Planned duration in minutes (must be between 1 and 480).",
    )
    skill_id: str | None = Field(
        default=None,
        max_length=64,
        description="Optional curriculum skill ID linked to this task.",
    )
    goal_label: str = Field(
        default="Study Plan",
        min_length=1,
        max_length=200,
        description="Short goal label categorizing the study task.",
    )


class ListStudyTasksArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status_filter: Literal["pending", "completed", "missed", "rescheduled"] | None = Field(
        default=None,
        description="Optional task status filter; omit to list all tasks.",
    )


def _handle_get_learning_path(ctx: ToolExecutionContext, _args: EmptyArgs):
    return learning_service.get_learning_path(ctx.db, ctx.user_id)


def _handle_get_revision_plan(ctx: ToolExecutionContext, args: GetRevisionPlanArgs):
    plan = learning_service.get_revision_recommendations(
        ctx.db,
        ctx.user_id,
        estimator=ctx.dkt_estimator,
    )
    return plan.model_copy(update={"recommendations": plan.recommendations[: args.limit]})


def _handle_get_skills_radar(ctx: ToolExecutionContext, _args: EmptyArgs):
    return analytics_service.get_skills_radar(ctx.db, ctx.user_id)


def _handle_search_study_materials(
    ctx: ToolExecutionContext,
    args: SearchStudyMaterialsArgs,
):
    if ctx.rag_embedder is None or ctx.vector_manager is None:
        return {
            "found_in_context": False,
            "answer": "No study materials uploaded or RAG components unavailable.",
            "citations": [],
        }

    return rag_pipeline.ask_question(
        ctx.db,
        ctx.user_id,
        question=args.question,
        embedder=ctx.rag_embedder,
        vector_manager=ctx.vector_manager,
        llm_client=ctx.llm_client,
        top_k=args.top_k,
    )


def _handle_create_study_task(ctx: ToolExecutionContext, args: CreateStudyTaskArgs):
    task_payload = TaskCreate(
        title=args.title,
        duration_minutes=args.duration_minutes,
        skill_id=args.skill_id,
        goal_label=args.goal_label,
    )
    task = planner_service.create_task(ctx.db, ctx.user_id, task_payload)
    return TaskOut.model_validate(task)


def _handle_list_study_tasks(ctx: ToolExecutionContext, args: ListStudyTasksArgs):
    tasks = planner_service.list_tasks(ctx.db, ctx.user_id)
    if args.status_filter is not None:
        tasks = [task for task in tasks if task.status == args.status_filter]
    return [TaskOut.model_validate(task) for task in tasks]


def build_default_tool_registry() -> ToolRegistry:
    """Register the 6 core Limitless learner tools over Phase 1–4 domain services."""
    registry = ToolRegistry()
    tools = [
        ToolDefinition(
            name="get_learning_path",
            description=(
                "Fetch the student's current 6-stage learning cycle progress and "
                "per-skill mastery state."
            ),
            args_schema=EmptyArgs,
            handler=_handle_get_learning_path,
        ),
        ToolDefinition(
            name="get_revision_plan",
            description=(
                "Compute DKT mastery and Ebbinghaus spaced-repetition revision "
                "recommendations ordered by urgency."
            ),
            args_schema=GetRevisionPlanArgs,
            handler=_handle_get_revision_plan,
        ),
        ToolDefinition(
            name="get_skills_radar",
            description=(
                "Inspect demonstrated vs. required mastery across curriculum skills, "
                "identifying gaps and unassessed topics."
            ),
            args_schema=EmptyArgs,
            handler=_handle_get_skills_radar,
        ),
        ToolDefinition(
            name="search_study_materials",
            description=(
                "Search the student's uploaded PDF/Markdown study notes via RAG and "
                "return grounded answers with citations."
            ),
            args_schema=SearchStudyMaterialsArgs,
            handler=_handle_search_study_materials,
        ),
        ToolDefinition(
            name="create_study_task",
            description=(
                "Schedule a focused study task in the student's planner (persisted "
                "in PostgreSQL)."
            ),
            args_schema=CreateStudyTaskArgs,
            handler=_handle_create_study_task,
        ),
        ToolDefinition(
            name="list_study_tasks",
            description=(
                "List the student's scheduled study tasks, optionally filtered by "
                "pending, completed, missed, or rescheduled status."
            ),
            args_schema=ListStudyTasksArgs,
            handler=_handle_list_study_tasks,
        ),
    ]
    for tool in tools:
        registry.register(tool)
    return registry
