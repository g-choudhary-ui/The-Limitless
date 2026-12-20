from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SkillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    subject: str
    title: str
    description: str
    difficulty: str
    estimated_minutes: int
    prerequisites: list[str] = Field(default_factory=list)


class QuestionOptionPublicOut(BaseModel):
    # Strip private grading keys (is_correct, misconception, feedback) from API responses.
    model_config = ConfigDict(extra="ignore")

    id: str
    text: str


class QuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    skill_id: str
    prompt: str
    options: list[QuestionOptionPublicOut]
    concept_tested: str
    difficulty: str
    question_type: str


class AssessmentSubmitRequest(BaseModel):
    skill_id: str = Field(..., min_length=1, max_length=64)
    question_id: str = Field(..., min_length=1, max_length=64)
    selected_option_id: str = Field(..., min_length=1, max_length=64)
    confidence_level: Literal["low", "medium", "high"] = "medium"
    time_spent_ms: int | None = Field(default=None, ge=0, le=3_600_000)


class AssessmentSubmitOut(BaseModel):
    is_correct: bool
    selected_option_id: str
    feedback: str
    diagnosed_misconception: str | None = None
    concept_tested: str
    updated_mastery_score: float = Field(..., ge=0.0, le=100.0)
    new_status: str
    suggested_next_stage: int = Field(..., ge=1, le=6)
    mastery_source: Literal["dkt_lstm", "heuristic"] = "heuristic"


class UserSkillStateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    skill_id: str
    mastery_score: float = Field(..., ge=0.0, le=100.0)
    evidence_count: int = Field(..., ge=0)
    status: str
    last_assessed_at: datetime | None = None


class CycleStageOut(BaseModel):
    stage: int = Field(..., ge=1, le=6)
    name: str
    description: str
    completed: bool
    active: bool


class LearningPathOut(BaseModel):
    current_cycle_stage: int = Field(..., ge=1, le=6)
    stages: list[CycleStageOut]
    skill_states: list[UserSkillStateOut]


class RevisionRecommendationOut(BaseModel):
    skill_id: str
    title: str
    status: str
    dkt_mastery_score: float = Field(..., ge=0.0, le=100.0)
    effective_retention: float = Field(..., ge=0.0, le=100.0)
    days_since_last_practice: float = Field(..., ge=0.0)
    priority: Literal["high", "medium", "low"]
    recommended_format: str
    reason: str


class RevisionPlanOut(BaseModel):
    mastery_source: Literal["dkt_lstm", "heuristic"]
    best_strategy_format: str
    recommendations: list[RevisionRecommendationOut]
