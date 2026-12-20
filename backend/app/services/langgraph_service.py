from typing import Any, Literal
import uuid

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundError, WorkflowConflictError
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.models.langgraph_checkpoint import LangGraphCheckpoint
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager
from app.schemas.workflows import (
    LangGraphResumeIn,
    LangGraphRunOut,
    LangGraphStartIn,
)
from app.workflows import (
    CoachingWorkflowContext,
    SqlAlchemyCheckpointSaver,
    build_langgraph_coaching_app,
)


def _has_user_thread(db: Session, user_id: uuid.UUID, thread_id: str) -> bool:
    stmt = (
        select(LangGraphCheckpoint.checkpoint_id)
        .where(
            LangGraphCheckpoint.user_id == user_id,
            LangGraphCheckpoint.thread_id == thread_id,
        )
        .limit(1)
    )
    return db.scalar(stmt) is not None


def _extract_interrupt_payload(snapshot: Any) -> dict[str, Any] | None:
    for task in getattr(snapshot, "tasks", ()) or ():
        for intr in getattr(task, "interrupts", ()) or ():
            val = getattr(intr, "value", None)
            if isinstance(val, dict):
                return val
            if val is not None:
                return {"value": val}

    for intr in getattr(snapshot, "interrupts", ()) or ():
        val = getattr(intr, "value", None)
        if isinstance(val, dict):
            return val
        if val is not None:
            return {"value": val}

    return None


def _build_run_out(thread_id: str, snapshot: Any) -> LangGraphRunOut:
    next_nodes = list(getattr(snapshot, "next", ()) or ())
    interrupt_payload = _extract_interrupt_payload(snapshot)
    status: Literal["paused", "completed"] = (
        "paused" if (next_nodes or interrupt_payload is not None) else "completed"
    )
    return LangGraphRunOut(
        thread_id=thread_id,
        status=status,
        next_nodes=next_nodes,
        interrupt_payload=interrupt_payload,
        state=dict(getattr(snapshot, "values", {}) or {}),
    )


def _build_graph(
    db: Session,
    user_id: uuid.UUID,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
):
    ctx = CoachingWorkflowContext(
        db=db,
        user_id=user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    checkpointer = SqlAlchemyCheckpointSaver(db, user_id)
    return build_langgraph_coaching_app(ctx, checkpointer=checkpointer)


def start_langgraph_coaching(
    db: Session,
    user_id: uuid.UUID,
    payload: LangGraphStartIn,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
) -> LangGraphRunOut:
    thread_id = str(uuid.uuid4())
    graph = _build_graph(
        db,
        user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 12,
    }
    initial_state = {
        "target_skill_id": payload.target_skill_id,
        "goal_label": payload.goal_label,
        "auto_schedule": payload.auto_schedule,
        "include_practice_question": payload.include_practice_question,
        "mastery_threshold": payload.mastery_threshold,
        "require_approval": payload.require_approval,
        "node_history": [],
    }
    graph.invoke(initial_state, config=config, durability="sync")
    db.commit()
    snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    return _build_run_out(thread_id, snapshot)


def get_langgraph_coaching_state(
    db: Session,
    user_id: uuid.UUID,
    thread_id: str,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
) -> LangGraphRunOut:
    if not _has_user_thread(db, user_id, thread_id):
        raise ResourceNotFoundError(f"LangGraph thread '{thread_id}' not found.")

    graph = _build_graph(
        db,
        user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    return _build_run_out(thread_id, snapshot)


def resume_langgraph_coaching(
    db: Session,
    user_id: uuid.UUID,
    thread_id: str,
    payload: LangGraphResumeIn,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
) -> LangGraphRunOut:
    if not _has_user_thread(db, user_id, thread_id):
        raise ResourceNotFoundError(f"LangGraph thread '{thread_id}' not found.")

    graph = _build_graph(
        db,
        user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 12}
    snapshot = graph.get_state(config)
    interrupt_payload = _extract_interrupt_payload(snapshot)
    if not snapshot.next and interrupt_payload is None:
        raise WorkflowConflictError(
            f"LangGraph thread '{thread_id}' is already completed and cannot be resumed."
        )

    graph.invoke(
        Command(
            resume={
                "approved": payload.approved,
                "custom_task_title": payload.custom_task_title,
                "custom_duration_minutes": payload.custom_duration_minutes,
            }
        ),
        config=config,
        durability="sync",
    )
    db.commit()
    updated_snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    return _build_run_out(thread_id, updated_snapshot)
