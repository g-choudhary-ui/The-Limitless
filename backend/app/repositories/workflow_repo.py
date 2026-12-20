import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.workflow import WorkflowRun


def create_run(db: Session, run_obj: WorkflowRun) -> WorkflowRun:
    db.add(run_obj)
    db.flush()
    return run_obj


def get_run_for_user(
    db: Session,
    run_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> WorkflowRun | None:
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id,
        WorkflowRun.user_id == user_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def list_runs_for_user(db: Session, user_id: uuid.UUID) -> list[WorkflowRun]:
    stmt = (
        select(WorkflowRun)
        .where(WorkflowRun.user_id == user_id)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
    )
    return list(db.scalars(stmt).all())


def save_run(db: Session, run_obj: WorkflowRun) -> WorkflowRun:
    db.add(run_obj)
    db.flush()
    return run_obj
