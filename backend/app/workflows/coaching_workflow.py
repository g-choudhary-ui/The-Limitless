from dataclasses import dataclass
from typing import Any
import uuid

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundError
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.rag import pipeline as rag_pipeline
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager
from app.repositories import learning_repo
from app.schemas.planner import TaskCreate, TaskOut
from app.services import ai_tutor_service, analytics_service, learning_service, planner_service
from app.workflows.engine import END, PAUSE, WorkflowGraph


@dataclass(frozen=True)
class CoachingWorkflowContext:
    """Trusted server-side dependencies injected into the coaching workflow."""

    db: Session
    user_id: uuid.UUID
    dkt_estimator: MasteryEstimator | None = None
    rag_embedder: EmbeddingProvider | None = None
    vector_manager: UserVectorIndexManager | None = None
    llm_client: StructuredLLMClient | None = None


class CoachingWorkflowState(BaseModel):
    # Controls
    target_skill_id: str | None = None
    goal_label: str = "Targeted Mastery"
    auto_schedule: bool = True
    include_practice_question: bool = True
    mastery_threshold: float = Field(default=0.80, gt=0.0, le=1.0)
    require_approval: bool = False
    approval_granted: bool | None = None
    custom_task_title: str | None = None
    custom_duration_minutes: int | None = Field(default=None, ge=5, le=480)

    # Outputs populated across nodes
    diagnosed_skill_id: str | None = None
    diagnosed_skill_title: str | None = None
    mastery_probability: float = 0.0
    retention_score: float = 0.0
    recommended_format: str = "worked_example"
    all_mastered: bool = False
    misconception_summary: str | None = None
    rag_answer: str | None = None
    rag_citations: list[dict[str, Any]] = Field(default_factory=list)
    explanation_payload: dict[str, Any] | None = None
    practice_question: dict[str, Any] | None = None
    created_task: dict[str, Any] | None = None
    final_summary: str = ""
    node_history: list[str] = Field(default_factory=list)


def diagnose_profile(
    state: CoachingWorkflowState,
    ctx: CoachingWorkflowContext,
) -> CoachingWorkflowState:
    plan = learning_service.get_revision_recommendations(
        ctx.db,
        ctx.user_id,
        estimator=ctx.dkt_estimator,
    )
    radar = analytics_service.get_skills_radar(ctx.db, ctx.user_id)

    radar_by_id = {skill.skill_id: skill for skill in radar.skills}
    rev_by_id = {rec.skill_id: rec for rec in plan.recommendations}

    if state.target_skill_id is not None:
        if state.target_skill_id not in rev_by_id:
            raise ResourceNotFoundError(f"Skill '{state.target_skill_id}' not found.")
        selected_rev = rev_by_id[state.target_skill_id]
        selected_radar = radar_by_id[state.target_skill_id]
        all_mastered = False
    else:
        weak_recs = [
            rec
            for rec in plan.recommendations
            if not radar_by_id[rec.skill_id].assessed
            or rec.status == "gap_detected"
            or (radar_by_id[rec.skill_id].demonstrated / 100.0) < state.mastery_threshold
            or (rec.effective_retention / 100.0) < state.mastery_threshold
        ]
        if not weak_recs:
            top_rec = plan.recommendations[0] if plan.recommendations else None
            top_radar = radar_by_id.get(top_rec.skill_id) if top_rec else None
            mastery_prob = (
                round(top_radar.demonstrated / 100.0, 4) if top_radar else 1.0
            )
            return state.model_copy(
                update={
                    "diagnosed_skill_id": top_rec.skill_id if top_rec else None,
                    "diagnosed_skill_title": top_rec.title if top_rec else None,
                    "mastery_probability": mastery_prob,
                    "retention_score": top_rec.effective_retention if top_rec else 100.0,
                    "recommended_format": plan.best_strategy_format,
                    "all_mastered": True,
                    "node_history": [*state.node_history, "diagnose_profile"],
                }
            )
        selected_rev = weak_recs[0]
        selected_radar = radar_by_id[selected_rev.skill_id]
        all_mastered = False

    mastery_pct = (
        selected_radar.demonstrated
        if selected_radar.assessed
        else selected_rev.dkt_mastery_score
    )
    return state.model_copy(
        update={
            "diagnosed_skill_id": selected_rev.skill_id,
            "diagnosed_skill_title": selected_rev.title,
            "mastery_probability": round(mastery_pct / 100.0, 4),
            "retention_score": selected_rev.effective_retention,
            "recommended_format": selected_rev.recommended_format,
            "all_mastered": all_mastered,
            "node_history": [*state.node_history, "diagnose_profile"],
        }
    )


def route_after_diagnosis(state: CoachingWorkflowState) -> str:
    return "summarize_mastery" if state.all_mastered else "investigate_misconception"


def summarize_mastery(
    state: CoachingWorkflowState,
    _ctx: CoachingWorkflowContext,
) -> CoachingWorkflowState:
    pct = round(state.mastery_threshold * 100)
    summary = (
        f"All curriculum skills meet or exceed your {pct}% mastery and retention threshold. "
        f"Keep momentum with light spaced reviews using your top format ({state.recommended_format})."
    )
    return state.model_copy(
        update={
            "final_summary": summary,
            "node_history": [*state.node_history, "summarize_mastery"],
        }
    )


def investigate_misconception(
    state: CoachingWorkflowState,
    ctx: CoachingWorkflowContext,
) -> CoachingWorkflowState:
    skill_id = state.diagnosed_skill_id
    if skill_id is None:
        raise ResourceNotFoundError("No diagnosed skill available for investigation.")

    latest_misconception = learning_repo.get_latest_misconception(
        ctx.db, ctx.user_id, skill_id
    )
    misconception_summary = (
        latest_misconception
        or f"Needs targeted reinforcement in {state.diagnosed_skill_title or skill_id}"
    )

    rag_answer: str | None = None
    rag_citations: list[dict[str, Any]] = []
    if ctx.rag_embedder is not None and ctx.vector_manager is not None:
        rag_res = rag_pipeline.ask_question(
            ctx.db,
            ctx.user_id,
            question=(
                f"Explain core invariants and common mistakes for "
                f"{state.diagnosed_skill_title or skill_id}: {misconception_summary}"
            ),
            embedder=ctx.rag_embedder,
            vector_manager=ctx.vector_manager,
            llm_client=ctx.llm_client,
            top_k=3,
        )
        rag_answer = rag_res.answer
        rag_citations = [c.model_dump(mode="json") for c in rag_res.citations]

    return state.model_copy(
        update={
            "misconception_summary": misconception_summary,
            "rag_answer": rag_answer,
            "rag_citations": rag_citations,
            "node_history": [*state.node_history, "investigate_misconception"],
        }
    )


def generate_intervention(
    state: CoachingWorkflowState,
    ctx: CoachingWorkflowContext,
) -> CoachingWorkflowState:
    skill_id = state.diagnosed_skill_id
    if skill_id is None:
        raise ResourceNotFoundError("No diagnosed skill available for intervention.")

    explanation_out = ai_tutor_service.explain_misconception_with_fallback(
        ctx.db,
        ctx.user_id,
        ctx.llm_client,
        skill_id=skill_id,
        misconception=state.misconception_summary,
    )

    practice_payload: dict[str, Any] | None = None
    if state.include_practice_question:
        question_out = ai_tutor_service.generate_and_save_adaptive_question(
            ctx.db,
            ctx.user_id,
            ctx.llm_client,
            skill_id=skill_id,
            target_misconception=state.misconception_summary,
        )
        practice_payload = question_out.model_dump(mode="json")

    return state.model_copy(
        update={
            "explanation_payload": explanation_out.model_dump(mode="json"),
            "practice_question": practice_payload,
            "node_history": [*state.node_history, "generate_intervention"],
        }
    )


def route_after_intervention(state: CoachingWorkflowState) -> str:
    if state.require_approval and state.approval_granted is None:
        return PAUSE
    return "plan_next_step"


def plan_next_step(
    state: CoachingWorkflowState,
    ctx: CoachingWorkflowContext,
) -> CoachingWorkflowState:
    skill_id = state.diagnosed_skill_id
    skill_title = state.diagnosed_skill_title or skill_id or "Target Skill"
    created_task_payload: dict[str, Any] | None = state.created_task

    should_schedule = (
        created_task_payload is None
        and state.auto_schedule
        and skill_id is not None
        and (not state.require_approval or state.approval_granted is True)
    )
    if should_schedule:
        task_title = (state.custom_task_title or "").strip() or (
            f"Review {skill_title} ({state.recommended_format})"
        )
        duration_minutes = state.custom_duration_minutes or 25
        task = planner_service.create_task(
            ctx.db,
            ctx.user_id,
            TaskCreate(
                title=task_title,
                duration_minutes=duration_minutes,
                skill_id=skill_id,
                goal_label=state.goal_label,
            ),
        )
        created_task_payload = TaskOut.model_validate(task).model_dump(mode="json")

    parts = [
        f"Diagnosed focus skill: {skill_title} "
        f"(retention={state.retention_score:.1f}%, format={state.recommended_format}).",
        f"Misconception focus: {state.misconception_summary}.",
        f"Grounded study citations retrieved: {len(state.rag_citations)}.",
        "Prepared tailored explanation"
        + (" and persisted adaptive practice question." if state.practice_question else "."),
    ]
    if created_task_payload is not None:
        parts.append(
            f"Scheduled {created_task_payload['duration_minutes']}-minute task: "
            f"'{created_task_payload['title']}'."
        )
    elif state.require_approval and state.approval_granted is False:
        parts.append("Study task scheduling declined by student.")
    else:
        parts.append("Skipped task creation (auto_schedule=False).")

    return state.model_copy(
        update={
            "created_task": created_task_payload,
            "final_summary": " ".join(parts),
            "node_history": [*state.node_history, "plan_next_step"],
        }
    )


def build_coaching_workflow() -> WorkflowGraph[CoachingWorkflowState, CoachingWorkflowContext]:
    """Assemble and validate Limitless's 5-node diagnostic-to-plan coaching workflow."""
    graph: WorkflowGraph[CoachingWorkflowState, CoachingWorkflowContext] = WorkflowGraph()
    graph.add_node("diagnose_profile", diagnose_profile)
    graph.add_node("summarize_mastery", summarize_mastery)
    graph.add_node("investigate_misconception", investigate_misconception)
    graph.add_node("generate_intervention", generate_intervention)
    graph.add_node("plan_next_step", plan_next_step)

    graph.set_entry_point("diagnose_profile")
    graph.add_conditional_edges("diagnose_profile", route_after_diagnosis)
    graph.add_edge("summarize_mastery", END)
    graph.add_edge("investigate_misconception", "generate_intervention")
    graph.add_conditional_edges("generate_intervention", route_after_intervention)
    graph.add_edge("plan_next_step", END)

    return graph.compile()
