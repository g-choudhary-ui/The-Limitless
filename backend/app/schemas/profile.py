from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HealthOut(BaseModel):
    status: str
    platform: str
    environment: str
    database_connected: bool
    llm_configured: bool


class OnboardingRequest(BaseModel):
    current_study: str | None = Field(default=None, max_length=200)
    goals: list[str] = Field(default_factory=list)
    comfortable_subjects: list[str] = Field(default_factory=list)
    hard_topics: list[str] = Field(default_factory=list)
    stuck_reaction: str | None = None
    difficulty_type: Literal[
        "understanding", "remembering", "application", "explanation"
    ] | None = None
    preferred_format: Literal[
        "worked_example", "visual_diagram", "active_practice", "structured_text"
    ] | None = None
    daily_study_hours: float = Field(default=1.5, gt=0.0, le=16.0)
    schedule_preference: Literal["flexible", "fixed"] = "flexible"
    planning_barriers: list[str] = Field(default_factory=list)
    academic_baseline: dict[str, Any] = Field(default_factory=dict)

    @field_validator("goals", "comfortable_subjects", "hard_topics", "planning_barriers")
    @classmethod
    def clean_string_list(cls, values: list[str]) -> list[str]:
        return [item.strip() for item in values if item and item.strip()]


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    current_study: str | None
    goals: list[str]
    comfortable_subjects: list[str]
    hard_topics: list[str]
    stuck_reaction: str | None
    difficulty_type: str | None
    preferred_format: str | None
    daily_study_hours: float
    schedule_preference: str
    planning_barriers: list[str]
    academic_baseline: dict[str, Any]
    current_cycle_stage: int = Field(..., ge=1, le=6)
    updated_at: datetime
