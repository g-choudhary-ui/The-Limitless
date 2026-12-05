import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.planning import Reflection, StrategyExperiment, StudyTask
from app.models.user import LearnerProfile


def get_profile_by_user(db: Session, user_id: uuid.UUID) -> LearnerProfile | None:
    stmt = select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    return db.scalars(stmt).first()


def list_tasks(db: Session, user_id: uuid.UUID) -> list[StudyTask]:
    stmt = (
        select(StudyTask)
        .where(StudyTask.user_id == user_id)
        .order_by(StudyTask.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def get_task_for_user(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
) -> StudyTask | None:
    stmt = select(StudyTask).where(
        StudyTask.id == task_id,
        StudyTask.user_id == user_id,
    )
    return db.scalars(stmt).first()


def create_task(db: Session, task_obj: StudyTask) -> StudyTask:
    db.add(task_obj)
    db.flush()
    return task_obj


def create_strategy_experiment(
    db: Session,
    exp_obj: StrategyExperiment,
) -> StrategyExperiment:
    db.add(exp_obj)
    db.flush()
    return exp_obj


def list_strategy_experiments(
    db: Session,
    user_id: uuid.UUID,
) -> list[StrategyExperiment]:
    stmt = (
        select(StrategyExperiment)
        .where(StrategyExperiment.user_id == user_id)
        .order_by(StrategyExperiment.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def create_reflection(db: Session, reflection_obj: Reflection) -> Reflection:
    db.add(reflection_obj)
    db.flush()
    return reflection_obj


def list_reflections(db: Session, user_id: uuid.UUID) -> list[Reflection]:
    stmt = (
        select(Reflection)
        .where(Reflection.user_id == user_id)
        .order_by(Reflection.created_at.desc())
    )
    return list(db.scalars(stmt).all())
