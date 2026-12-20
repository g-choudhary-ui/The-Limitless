from dataclasses import dataclass
import logging
from typing import Any, Callable
import uuid

from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.core.exceptions import LimitlessDomainError
from app.dkt.predictor import MasteryEstimator
from app.llm.base import StructuredLLMClient
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager

logger = logging.getLogger(__name__)
_JSON_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


def _normalize_output(value: Any) -> dict[str, Any] | list[Any] | None:
    if value is None:
        return None
    dumped = _JSON_ADAPTER.dump_python(value, mode="json")
    if isinstance(dumped, (dict, list)):
        return dumped
    return {"value": dumped}


@dataclass(frozen=True)
class ToolExecutionContext:
    """Trusted server-side dependencies injected per tool call (never LLM-controlled)."""

    db: Session
    user_id: uuid.UUID
    dkt_estimator: MasteryEstimator | None = None
    rag_embedder: EmbeddingProvider | None = None
    vector_manager: UserVectorIndexManager | None = None
    llm_client: StructuredLLMClient | None = None


class ToolExecutionResult(BaseModel):
    """Structured tool outcome safe to serialize directly into LLM function responses."""

    tool_name: str
    success: bool
    data: dict[str, Any] | list[Any] | None = None
    error: str | None = None

    def to_llm_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


@dataclass(frozen=True)
class ToolDefinition:
    """Registered tool metadata, Pydantic argument contract, and Python handler."""

    name: str
    description: str
    args_schema: type[BaseModel]
    handler: Callable[[ToolExecutionContext, Any], Any]

    def json_schema(self) -> dict[str, Any]:
        return self.args_schema.model_json_schema()


class ToolRegistry:
    """Registry validating untrusted tool arguments and injecting server-side context."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        cleaned_name = tool.name.strip()
        if not cleaned_name:
            raise ValueError("Tool name cannot be empty.")
        if cleaned_name in self._tools:
            raise ValueError(f"Tool '{cleaned_name}' is already registered.")
        self._tools[cleaned_name] = tool

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def dispatch(
        self,
        ctx: ToolExecutionContext,
        name: str,
        raw_args: dict[str, Any] | None = None,
    ) -> ToolExecutionResult:
        tool = self._tools.get(name)
        if tool is None:
            available = ", ".join(sorted(self._tools))
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=f"Unknown tool '{name}'. Available tools: {available}.",
            )

        args_payload = {} if raw_args is None else raw_args
        if not isinstance(args_payload, dict):
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=f"Arguments for tool '{name}' must be a JSON object.",
            )

        try:
            validated_args = tool.args_schema.model_validate(args_payload)
        except ValidationError as exc:
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=f"Invalid arguments for '{name}': {exc}",
            )

        try:
            raw_result = tool.handler(ctx, validated_args)
        except LimitlessDomainError as exc:
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=str(exc),
            )
        except Exception as exc:
            logger.exception("Unexpected error executing tool '%s'", name)
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=f"Tool '{name}' execution error: {exc}",
            )

        return ToolExecutionResult(
            tool_name=name,
            success=True,
            data=_normalize_output(raw_result),
        )
