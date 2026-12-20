import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.planner import (
    ReflectionCreate,
    ReflectionOut,
    StrategyExperimentCreate,
    StrategyExperimentOut,
    TaskBarrierRequest,
    TaskCreate,
    TaskOut,
    TaskUpdate,
)
from app.services import planner_service

router = APIRouter(tags=["Planner"])


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.list_tasks(db, current_user.id)


@router.post("/tasks", status_code=status.HTTP_201_CREATED, response_model=TaskOut)
def create_task(
    payload: TaskCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.create_task(db, current_user.id, payload)


@router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.update_task(db, current_user.id, task_id, payload)


@router.post("/tasks/{task_id}/barrier", response_model=TaskOut)
def record_task_barrier(
    task_id: uuid.UUID,
    payload: TaskBarrierRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.record_barrier(db, current_user.id, task_id, payload)


@router.post(
    "/strategy-experiments",
    status_code=status.HTTP_201_CREATED,
    response_model=StrategyExperimentOut,
)
def create_strategy_experiment(
    payload: StrategyExperimentCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.record_strategy_experiment(db, current_user.id, payload)


@router.get("/strategy-experiments", response_model=list[StrategyExperimentOut])
def list_strategy_experiments(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.list_strategy_experiments(db, current_user.id)


@router.post(
    "/reflections",
    status_code=status.HTTP_201_CREATED,
    response_model=ReflectionOut,
)
def create_reflection(
    payload: ReflectionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.create_reflection(db, current_user.id, payload)


@router.get("/reflections", response_model=list[ReflectionOut])
def list_reflections(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return planner_service.list_reflections(db, current_user.id)
