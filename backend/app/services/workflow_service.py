import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundError, WorkflowConflictError
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.models.workflow import WorkflowRun
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager
from app.repositories import workflow_repo
from app.schemas.workflows import CoachingWorkflowResumeIn, CoachingWorkflowStartIn
from app.workflows import (
    CoachingWorkflowContext,
    CoachingWorkflowState,
    build_coaching_workflow,
)

_RESUME_NODE_AFTER_PAUSE = {
    "generate_intervention": "plan_next_step",
}


def start_coaching_workflow(
    db: Session,
    user_id: uuid.UUID,
    payload: CoachingWorkflowStartIn,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
) -> WorkflowRun:
    initial_state = CoachingWorkflowState(
        target_skill_id=payload.target_skill_id,
        goal_label=payload.goal_label,
        auto_schedule=payload.auto_schedule,
        include_practice_question=payload.include_practice_question,
        mastery_threshold=payload.mastery_threshold,
        require_approval=payload.require_approval,
    )
    ctx = CoachingWorkflowContext(
        db=db,
        user_id=user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )

    graph = build_coaching_workflow()
    result = graph.run(initial_state, ctx)

    resume_node: str | None = None
    if result.status == "paused":
        last_node = result.trace[-1].node_name if result.trace else None
        resume_node = _RESUME_NODE_AFTER_PAUSE.get(last_node or "")
        if resume_node is None:
            raise WorkflowConflictError(
                f"Cannot determine resume node after pausing at '{last_node}'."
            )

    run = WorkflowRun(
        user_id=user_id,
        workflow_name="coaching_workflow",
        status=result.status,
        current_node=result.current_node,
        resume_node=resume_node,
        state_json=result.state.model_dump(mode="json"),
        trace_json=[event.model_dump(mode="json") for event in result.trace],
        steps_executed=result.steps_executed,
    )
    workflow_repo.create_run(db, run)
    db.commit()
    db.refresh(run)
    return run


def get_coaching_run(
    db: Session,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> WorkflowRun:
    run = workflow_repo.get_run_for_user(db, run_id, user_id)
    if run is None:
        raise ResourceNotFoundError(f"Workflow run '{run_id}' not found.")
    return run


def list_coaching_runs(
    db: Session,
    user_id: uuid.UUID,
) -> list[WorkflowRun]:
    return workflow_repo.list_runs_for_user(db, user_id)


def resume_coaching_workflow(
    db: Session,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: CoachingWorkflowResumeIn,
    *,
    dkt_estimator: MasteryEstimator | None = None,
    rag_embedder: EmbeddingProvider | None = None,
    vector_manager: UserVectorIndexManager | None = None,
    llm_client: StructuredLLMClient | None = None,
) -> WorkflowRun:
    run = workflow_repo.get_run_for_user(db, run_id, user_id, for_update=True)
    if run is None:
        raise ResourceNotFoundError(f"Workflow run '{run_id}' not found.")

    if run.status != "paused" or not run.resume_node:
        raise WorkflowConflictError(
            f"Workflow run '{run_id}' has status '{run.status}' and cannot be resumed."
        )

    prior_state = CoachingWorkflowState.model_validate(run.state_json)
    updated_state = prior_state.model_copy(
        update={
            "approval_granted": payload.approved,
            "custom_task_title": payload.custom_task_title,
            "custom_duration_minutes": payload.custom_duration_minutes,
        }
    )

    ctx = CoachingWorkflowContext(
        db=db,
        user_id=user_id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    graph = build_coaching_workflow()
    resumed = graph.run(updated_state, ctx, start_node=run.resume_node)

    offset = run.steps_executed
    appended_trace = [
        event.model_copy(update={"step_index": offset + event.step_index}).model_dump(mode="json")
        for event in resumed.trace
    ]

    run.status = resumed.status
    run.current_node = resumed.current_node
    run.resume_node = None
    run.state_json = resumed.state.model_dump(mode="json")
    run.trace_json = [*run.trace_json, *appended_trace]
    run.steps_executed = offset + resumed.steps_executed

    workflow_repo.save_run(db, run)
    db.commit()
    db.refresh(run)
    return run
