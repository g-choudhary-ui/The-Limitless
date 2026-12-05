from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.learning import QuestionOut


class ExpressionEvalAIOut(BaseModel):
    conceptual_score: int = Field(..., ge=0, le=100)
    clarity_score: int = Field(..., ge=0, le=100)
    structure_score: int = Field(..., ge=0, le=100)
    diagnosis: Literal[
        "conceptual_gap", "expression_difficulty", "sound_understanding"
    ]
    diagnosis_explanation: str = Field(..., min_length=5)
    strengths: list[str] = Field(..., min_length=1)
    missing_key_points: list[str] = Field(default_factory=list)
    refined_version: str = Field(..., min_length=5)
    recommended_exercise: str = Field(..., min_length=5)


class AdaptiveExplanationAIOut(BaseModel):
    title: str = Field(..., min_length=3)
    format_used: Literal[
        "worked_example", "visual_diagram", "active_practice", "structured_text"
    ]
    core_intuition: str = Field(..., min_length=5)
    tailored_walkthrough: str = Field(..., min_length=10)
    common_trap_warning: str = Field(..., min_length=5)
    quick_check_question: str = Field(..., min_length=5)


class GeneratedQuestionOption(BaseModel):
    id: Literal["A", "B", "C", "D"]
    text: str = Field(..., min_length=2)
    is_correct: bool
    misconception: str | None = None
    feedback: str = Field(..., min_length=3)


class GeneratedQuestionAIOut(BaseModel):
    prompt: str = Field(..., min_length=10)
    concept_tested: str = Field(..., min_length=3)
    difficulty: str = Field(..., min_length=2)
    options: list[GeneratedQuestionOption]

    @model_validator(mode="after")
    def validate_mcq_invariants(self) -> "GeneratedQuestionAIOut":
        if len(self.options) != 4:
            raise ValueError("Generated MCQ must contain exactly 4 options.")

        option_ids = [opt.id for opt in self.options]
        if set(option_ids) != {"A", "B", "C", "D"} or len(set(option_ids)) != 4:
            raise ValueError("MCQ option IDs must uniquely cover A, B, C, and D.")

        correct_count = sum(1 for opt in self.options if opt.is_correct)
        if correct_count != 1:
            raise ValueError(
                f"MCQ must have exactly 1 correct option, got {correct_count}."
            )

        for opt in self.options:
            if opt.is_correct:
                if opt.misconception is not None and opt.misconception.strip():
                    raise ValueError(
                        f"Correct option {opt.id} must have misconception=None."
                    )
                opt.misconception = None
            else:
                if not opt.misconception or not opt.misconception.strip():
                    raise ValueError(
                        f"Incorrect distractor {opt.id} must specify a non-empty misconception tag."
                    )
                opt.misconception = opt.misconception.strip()

        return self


class AIMetadataOut(BaseModel):
    mode: Literal["live_gemini", "deterministic_fallback"]
    model: str
    latency_ms: int = Field(..., ge=0)
    total_tokens: int | None = None


class ExpressionEvalRequest(BaseModel):
    skill_id: str | None = Field(default=None, max_length=64)
    concept: str | None = Field(default=None, max_length=200)
    explanation: str = Field(..., min_length=3, max_length=4000)
    style: Literal["interview", "exam", "simple"] = "interview"

    @field_validator("explanation")
    @classmethod
    def strip_explanation(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Explanation must contain at least 3 non-whitespace characters.")
        return cleaned


class ExpressionEvalAPIOut(BaseModel):
    evaluation: ExpressionEvalAIOut
    meta: AIMetadataOut


class ExplainMisconceptionRequest(BaseModel):
    skill_id: str = Field(..., min_length=1, max_length=64)
    misconception: str | None = Field(default=None, max_length=128)


class AdaptiveExplanationAPIOut(BaseModel):
    explanation: AdaptiveExplanationAIOut
    meta: AIMetadataOut


class GenerateQuestionRequest(BaseModel):
    skill_id: str = Field(..., min_length=1, max_length=64)
    target_misconception: str | None = Field(default=None, max_length=128)
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class GeneratedQuestionAPIOut(BaseModel):
    question: QuestionOut
    meta: AIMetadataOut
