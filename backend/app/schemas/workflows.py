from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CoachingWorkflowStartIn(BaseModel):
    target_skill_id: str | None = Field(default=None, max_length=64)
    goal_label: str = Field(default="Targeted Mastery", min_length=1, max_length=200)
    auto_schedule: bool = True
    include_practice_question: bool = True
    mastery_threshold: float = Field(default=0.80, gt=0.0, le=1.0)
    require_approval: bool = False


class CoachingWorkflowResumeIn(BaseModel):
    approved: bool
    custom_task_title: str | None = Field(default=None, min_length=2, max_length=255)
    custom_duration_minutes: int | None = Field(default=None, ge=5, le=480)

    @field_validator("custom_task_title")
    @classmethod
    def clean_custom_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("custom_task_title must be at least 2 non-space characters.")
        return cleaned


class WorkflowRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    workflow_name: str
    status: Literal["running", "paused", "completed", "max_steps_reached"]
    current_node: str
    resume_node: str | None
    state_json: dict[str, Any]
    trace_json: list[dict[str, Any]]
    steps_executed: int
    created_at: datetime
    updated_at: datetime


class LangGraphStartIn(BaseModel):
    target_skill_id: str | None = Field(default=None, max_length=64)
    goal_label: str = Field(default="Targeted Mastery", min_length=1, max_length=200)
    auto_schedule: bool = True
    include_practice_question: bool = True
    mastery_threshold: float = Field(default=0.80, gt=0.0, le=1.0)
    require_approval: bool = False


class LangGraphResumeIn(BaseModel):
    approved: bool
    custom_task_title: str | None = Field(default=None, min_length=2, max_length=255)
    custom_duration_minutes: int | None = Field(default=None, ge=5, le=480)

    @field_validator("custom_task_title")
    @classmethod
    def clean_custom_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("custom_task_title must be at least 2 non-space characters.")
        return cleaned


class LangGraphRunOut(BaseModel):
    thread_id: str
    status: Literal["paused", "completed"]
    next_nodes: list[str]
    interrupt_payload: dict[str, Any] | None = None
    state: dict[str, Any]
