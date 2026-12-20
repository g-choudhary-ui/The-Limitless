from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    duration_minutes: int = Field(..., gt=0, le=480)
    skill_id: str | None = Field(default=None, max_length=64)
    goal_label: str = Field(default="General", min_length=1, max_length=200)
    scheduled_date: str = Field(default="Today", min_length=1, max_length=32)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Task title must be at least 2 characters long.")
        return cleaned


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    duration_minutes: int | None = Field(default=None, gt=0, le=480)
    status: Literal["pending", "completed", "missed", "rescheduled"] | None = None

    @field_validator("title")
    @classmethod
    def validate_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Task title must be at least 2 characters long.")
        return cleaned

    @model_validator(mode="after")
    def ensure_at_least_one_field(self) -> "TaskUpdate":
        if self.title is None and self.duration_minutes is None and self.status is None:
            raise ValueError("At least one field (title, duration_minutes, or status) must be provided.")
        return self


class TaskBarrierRequest(BaseModel):
    barrier_reason: Literal[
        "task_too_large",
        "unsure_where_to_start",
        "unexpected_responsibility",
        "needed_more_time",
        "need_different_approach",
    ]


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    skill_id: str | None
    title: str
    duration_minutes: int
    goal_label: str
    status: str
    scheduled_date: str
    barrier_reason: str | None
    adjustment_suggested: str | None
    created_at: datetime


class StrategyExperimentCreate(BaseModel):
    skill_id: str = Field(..., min_length=1, max_length=64)
    strategy_type: Literal[
        "worked_example", "visual_diagram", "active_practice", "structured_text"
    ]
    retention_score: float = Field(..., ge=0.0, le=100.0)
    clarity_rating: int = Field(..., ge=1, le=5)
    followup_correct: bool
    notes: str | None = Field(default=None, max_length=1000)


class StrategyExperimentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    skill_id: str
    strategy_type: str
    retention_score: float
    clarity_rating: int
    followup_correct: bool
    notes: str | None
    created_at: datetime


class ReflectionCreate(BaseModel):
    what_understood: str = Field(..., min_length=3)
    what_helped: str = Field(..., min_length=3)
    best_approach: str = Field(..., min_length=3)
    next_step: str = Field(..., min_length=3)

    @field_validator("what_understood", "what_helped", "best_approach", "next_step")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Reflection entry must contain at least 3 non-whitespace characters.")
        return cleaned


class ReflectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    what_understood: str
    what_helped: str
    best_approach: str
    next_step: str
    created_at: datetime
