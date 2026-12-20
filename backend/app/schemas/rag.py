from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.ai import AIMetadataOut


class StudyMaterialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    skill_id: str | None = None
    filename: str
    content_type: str
    chunk_count: int
    created_at: datetime


class RagAskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    top_k: int = Field(default=4, ge=1, le=10)
    min_score: float = Field(default=0.25, ge=0.0, le=1.0)
    material_id: uuid.UUID | None = None

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Question must contain at least 3 non-whitespace characters.")
        return cleaned


class RagAnswerAIOut(BaseModel):
    answer: str = Field(..., min_length=1)
    found_in_context: bool
    cited_chunk_ids: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low", "insufficient_context"]


class RagCitationOut(BaseModel):
    chunk_id: str
    material_id: uuid.UUID
    filename: str
    page_number: int
    score: float
    excerpt: str


class RagAskAPIOut(BaseModel):
    answer: str
    found_in_context: bool
    confidence: str
    citations: list[RagCitationOut]
    meta: AIMetadataOut
