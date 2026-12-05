from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_optional_llm_client
from app.db.session import get_db
from app.llm.base import StructuredLLMClient
from app.models.user import User
from app.schemas.ai import (
    AdaptiveExplanationAPIOut,
    ExplainMisconceptionRequest,
    ExpressionEvalAPIOut,
    ExpressionEvalRequest,
    GenerateQuestionRequest,
    GeneratedQuestionAPIOut,
)
from app.services import ai_tutor_service

router = APIRouter(prefix="/ai", tags=["AI Tutor"])


@router.post("/evaluate-expression", response_model=ExpressionEvalAPIOut)
def evaluate_expression(
    payload: ExpressionEvalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
) -> ExpressionEvalAPIOut:
    return ai_tutor_service.evaluate_expression_with_fallback(
        db,
        current_user.id,
        llm_client,
        student_explanation=payload.explanation,
        skill_id=payload.skill_id,
        concept=payload.concept,
        style=payload.style,
    )


@router.post("/explain-misconception", response_model=AdaptiveExplanationAPIOut)
def explain_misconception(
    payload: ExplainMisconceptionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
) -> AdaptiveExplanationAPIOut:
    return ai_tutor_service.explain_misconception_with_fallback(
        db,
        current_user.id,
        llm_client,
        skill_id=payload.skill_id,
        misconception=payload.misconception,
    )


@router.post(
    "/generate-question",
    status_code=status.HTTP_201_CREATED,
    response_model=GeneratedQuestionAPIOut,
)
def generate_question(
    payload: GenerateQuestionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
) -> GeneratedQuestionAPIOut:
    return ai_tutor_service.generate_and_save_adaptive_question(
        db,
        current_user.id,
        llm_client,
        skill_id=payload.skill_id,
        target_misconception=payload.target_misconception,
        difficulty=payload.difficulty,
    )
