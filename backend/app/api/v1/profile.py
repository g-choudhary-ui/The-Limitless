from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.profile import OnboardingRequest, ProfileOut
from app.services import planner_service

router = APIRouter(prefix="/profile", tags=["Profile"])


@router.get("", response_model=ProfileOut)
def get_my_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.get_profile(db, current_user.id)


@router.put("/onboarding", response_model=ProfileOut)
def update_my_onboarding(
    payload: OnboardingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.update_onboarding(db, current_user.id, payload)
