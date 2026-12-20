import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundError
from app.models.planning import Reflection, StrategyExperiment, StudyTask
from app.models.user import LearnerProfile
from app.repositories import learning_repo, planner_repo
from app.schemas.planner import (
    ReflectionCreate,
    StrategyExperimentCreate,
    TaskBarrierRequest,
    TaskCreate,
    TaskUpdate,
)
from app.schemas.profile import OnboardingRequest

BARRIER_ADJUSTMENTS = {
    "task_too_large": "Decompose this task into two focused 10-minute micro-steps.",
    "unsure_where_to_start": "Start with a worked example starter template before coding.",
    "unexpected_responsibility": "Rescheduled smoothly without penalty to fit your real schedule.",
    "needed_more_time": "Extended estimated duration so you can work without rushing.",
    "need_different_approach": "Switched recommended modality from theory reading to a visual walkthrough.",
}


def get_profile(db: Session, user_id: uuid.UUID) -> LearnerProfile:
    profile = planner_repo.get_profile_by_user(db, user_id)
    if profile is None:
        raise ResourceNotFoundError("Learner profile not found.")
    return profile


def update_onboarding(
    db: Session,
    user_id: uuid.UUID,
    payload: OnboardingRequest,
) -> LearnerProfile:
    profile = planner_repo.get_profile_by_user(db, user_id)
    if profile is None:
        profile = LearnerProfile(user_id=user_id, current_cycle_stage=1)
        db.add(profile)

    profile.current_study = payload.current_study
    profile.goals = payload.goals
    profile.comfortable_subjects = payload.comfortable_subjects
    profile.hard_topics = payload.hard_topics
    profile.stuck_reaction = payload.stuck_reaction
    profile.difficulty_type = payload.difficulty_type
    profile.preferred_format = payload.preferred_format
    profile.daily_study_hours = payload.daily_study_hours
    profile.schedule_preference = payload.schedule_preference
    profile.planning_barriers = payload.planning_barriers
    profile.academic_baseline = payload.academic_baseline
    profile.current_cycle_stage = max(profile.current_cycle_stage, 2)

    db.commit()
    db.refresh(profile)
    return profile


def list_tasks(db: Session, user_id: uuid.UUID) -> list[StudyTask]:
    return planner_repo.list_tasks(db, user_id)


def create_task(
    db: Session,
    user_id: uuid.UUID,
    payload: TaskCreate,
) -> StudyTask:
    if payload.skill_id is not None and learning_repo.get_skill(db, payload.skill_id) is None:
        raise ResourceNotFoundError(f"Skill '{payload.skill_id}' not found.")

    task = StudyTask(
        user_id=user_id,
        skill_id=payload.skill_id,
        title=payload.title,
        duration_minutes=payload.duration_minutes,
        goal_label=payload.goal_label,
        scheduled_date=payload.scheduled_date,
        status="pending",
    )
    planner_repo.create_task(db, task)
    db.commit()
    db.refresh(task)
    return task


def update_task(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    payload: TaskUpdate,
) -> StudyTask:
    task = planner_repo.get_task_for_user(db, user_id, task_id)
    if task is None:
        raise ResourceNotFoundError(f"Study task '{task_id}' not found.")

    if payload.title is not None:
        task.title = payload.title
    if payload.duration_minutes is not None:
        task.duration_minutes = payload.duration_minutes
    if payload.status is not None:
        task.status = payload.status

    db.commit()
    db.refresh(task)
    return task


def record_barrier(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    payload: TaskBarrierRequest,
) -> StudyTask:
    task = planner_repo.get_task_for_user(db, user_id, task_id)
    if task is None:
        raise ResourceNotFoundError(f"Study task '{task_id}' not found.")

    task.status = "rescheduled"
    task.barrier_reason = payload.barrier_reason
    task.adjustment_suggested = BARRIER_ADJUSTMENTS[payload.barrier_reason]

    db.commit()
    db.refresh(task)
    return task


def record_strategy_experiment(
    db: Session,
    user_id: uuid.UUID,
    payload: StrategyExperimentCreate,
) -> StrategyExperiment:
    if learning_repo.get_skill(db, payload.skill_id) is None:
        raise ResourceNotFoundError(f"Skill '{payload.skill_id}' not found.")

    exp = StrategyExperiment(
        user_id=user_id,
        skill_id=payload.skill_id,
        strategy_type=payload.strategy_type,
        retention_score=payload.retention_score,
        clarity_rating=payload.clarity_rating,
        followup_correct=payload.followup_correct,
        notes=payload.notes,
    )
    planner_repo.create_strategy_experiment(db, exp)
    db.commit()
    db.refresh(exp)
    return exp


def list_strategy_experiments(db: Session, user_id: uuid.UUID) -> list[StrategyExperiment]:
    return planner_repo.list_strategy_experiments(db, user_id)


def create_reflection(
    db: Session,
    user_id: uuid.UUID,
    payload: ReflectionCreate,
) -> Reflection:
    reflection = Reflection(
        user_id=user_id,
        what_understood=payload.what_understood,
        what_helped=payload.what_helped,
        best_approach=payload.best_approach,
        next_step=payload.next_step,
    )
    planner_repo.create_reflection(db, reflection)
    db.commit()
    db.refresh(reflection)
    return reflection


def list_reflections(db: Session, user_id: uuid.UUID) -> list[Reflection]:
    return planner_repo.list_reflections(db, user_id)
