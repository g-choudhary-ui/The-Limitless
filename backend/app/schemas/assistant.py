from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ToolCallTrace(BaseModel):
    iteration: int
    tool_name: str
    args: dict[str, Any]
    success: bool
    error: str | None = None
    data: dict[str, Any] | list[Any] | None = None


class AssistantChatIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    max_iterations: int = Field(default=5, ge=1, le=8)

    @field_validator("message")
    @classmethod
    def strip_and_validate_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Assistant message cannot be blank.")
        return cleaned


class AssistantChatOut(BaseModel):
    answer: str
    source: Literal["gemini_tools", "deterministic_fallback"]
    iterations_used: int
    tool_trace: list[ToolCallTrace]
