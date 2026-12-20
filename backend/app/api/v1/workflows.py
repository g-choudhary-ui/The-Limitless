import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_dkt_estimator,
    get_optional_llm_client,
    get_rag_embedder,
    get_vector_manager,
)
from app.db.session import get_db
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.models.user import User
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager
from app.schemas.workflows import (
    CoachingWorkflowResumeIn,
    CoachingWorkflowStartIn,
    WorkflowRunOut,
)
from app.services import workflow_service

router = APIRouter(prefix="/workflows", tags=["Workflows"])


@router.post("/coach/start", status_code=status.HTTP_201_CREATED, response_model=WorkflowRunOut)
def start_coaching_workflow(
    payload: CoachingWorkflowStartIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    dkt_estimator: MasteryEstimator = Depends(get_dkt_estimator),
    rag_embedder: EmbeddingProvider = Depends(get_rag_embedder),
    vector_manager: UserVectorIndexManager = Depends(get_vector_manager),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
):
    return workflow_service.start_coaching_workflow(
        db,
        current_user.id,
        payload,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )


@router.get("/coach", response_model=list[WorkflowRunOut])
def list_coaching_runs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return workflow_service.list_coaching_runs(db, current_user.id)


@router.get("/coach/{run_id}", response_model=WorkflowRunOut)
def get_coaching_run(
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return workflow_service.get_coaching_run(db, current_user.id, run_id)


@router.post("/coach/{run_id}/resume", response_model=WorkflowRunOut)
def resume_coaching_workflow(
    run_id: uuid.UUID,
    payload: CoachingWorkflowResumeIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    dkt_estimator: MasteryEstimator = Depends(get_dkt_estimator),
    rag_embedder: EmbeddingProvider = Depends(get_rag_embedder),
    vector_manager: UserVectorIndexManager = Depends(get_vector_manager),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
):
    return workflow_service.resume_coaching_workflow(
        db,
        current_user.id,
        run_id,
        payload,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
