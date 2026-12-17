from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_dkt_estimator
from app.db.session import get_db
from app.models.user import User
from app.dkt.predictor import MasteryEstimator
from app.schemas.learning import (
    AssessmentSubmitOut,
    AssessmentSubmitRequest,
    LearningPathOut,
    QuestionOut,
    RevisionPlanOut,
    SkillOut,
)
from app.services import learning_service

router = APIRouter(tags=["Learning"])


@router.get("/skills", response_model=list[SkillOut])
def list_skills(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return learning_service.list_skills(db)


@router.get("/skills/{skill_id}/questions", response_model=list[QuestionOut])
def get_skill_questions(
    skill_id: str,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return learning_service.get_questions_for_skill(db, skill_id)


@router.post("/assessments/submit", response_model=AssessmentSubmitOut)
def submit_assessment(
    payload: AssessmentSubmitRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    estimator: MasteryEstimator = Depends(get_dkt_estimator),
):
    return learning_service.submit_assessment(
        db,
        current_user.id,
        payload,
        estimator=estimator,
    )


@router.get("/learning-path", response_model=LearningPathOut)
def get_learning_path(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return learning_service.get_learning_path(db, current_user.id)


@router.get("/learning-path/revisions", response_model=RevisionPlanOut)
def get_learning_path_revisions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    estimator: MasteryEstimator = Depends(get_dkt_estimator),
):
    return learning_service.get_revision_recommendations(
        db,
        current_user.id,
        estimator=estimator,
    )
