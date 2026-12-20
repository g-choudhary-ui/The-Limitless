from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_dkt_estimator,
    get_optional_llm_client,
    get_optional_tool_client,
    get_rag_embedder,
    get_tool_registry,
    get_vector_manager,
)
from app.db.session import get_db
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.models.user import User
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager
from app.schemas.assistant import AssistantChatIn, AssistantChatOut
from app.tools import (
    ToolCallingModelClient,
    ToolExecutionContext,
    ToolRegistry,
    run_manual_tool_loop,
)

router = APIRouter(prefix="/assistant", tags=["Assistant"])


@router.post("/chat", response_model=AssistantChatOut)
def assistant_chat(
    payload: AssistantChatIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    dkt_estimator: MasteryEstimator = Depends(get_dkt_estimator),
    rag_embedder: EmbeddingProvider = Depends(get_rag_embedder),
    vector_manager: UserVectorIndexManager = Depends(get_vector_manager),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
    tool_client: ToolCallingModelClient | None = Depends(get_optional_tool_client),
    registry: ToolRegistry = Depends(get_tool_registry),
) -> AssistantChatOut:
    ctx = ToolExecutionContext(
        db=db,
        user_id=current_user.id,
        dkt_estimator=dkt_estimator,
        rag_embedder=rag_embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
    )
    outcome = run_manual_tool_loop(
        user_message=payload.message,
        ctx=ctx,
        registry=registry,
        model_client=tool_client,
        max_iterations=payload.max_iterations,
    )
    return AssistantChatOut.model_validate(outcome.model_dump())
