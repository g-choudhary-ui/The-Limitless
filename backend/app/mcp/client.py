from contextlib import AsyncExitStack
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any
import uuid

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

from app.core.exceptions import LLMConfigurationError, LLMServiceError
from app.schemas.assistant import ToolCallTrace
from app.tools.base import ToolExecutionResult
from app.tools.orchestrator import (
    ASSISTANT_SYSTEM_INSTRUCTION,
    AssistantTurnOutcome,
    ConversationMessage,
    ToolCallingModelClient,
    _summarize_tool_traces,
)

logger = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True)
class McpDiscoveredTool:
    """Adapter exposing MCP Tool metadata with Phase 5's .json_schema() interface."""

    name: str
    description: str
    input_schema: dict[str, Any]

    def json_schema(self) -> dict[str, Any]:
        return self.input_schema


def build_limitless_server_params(
    *,
    user_id: str | uuid.UUID | None = None,
    user_email: str | None = None,
    python_executable: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> StdioServerParameters:
    """Build stdio subprocess launch parameters injecting trusted student identity via env."""
    env = os.environ.copy()
    env.setdefault("TQDM_DISABLE", "1")
    env.setdefault("SQLALCHEMY_ECHO", "false")
    if extra_env:
        env.update(extra_env)

    if user_id is not None:
        env["LIMITLESS_MCP_USER_ID"] = str(user_id)
        env.pop("LIMITLESS_MCP_USER_EMAIL", None)
    elif user_email is not None:
        env["LIMITLESS_MCP_USER_EMAIL"] = user_email.strip().lower()
        env.pop("LIMITLESS_MCP_USER_ID", None)

    return StdioServerParameters(
        command=python_executable or sys.executable,
        args=["-m", "app.mcp.server"],
        env=env,
        cwd=BACKEND_DIR,
    )


def call_result_to_tool_execution_result(
    tool_name: str,
    result: types.CallToolResult,
) -> ToolExecutionResult:
    """Translate an MCP CallToolResult into Phase 5's ToolExecutionResult contract."""
    text_parts = [
        block.text
        for block in (result.content or [])
        if isinstance(getattr(block, "text", None), str)
    ]
    combined_text = "\n".join(text_parts).strip()

    if getattr(result, "is_error", False):
        return ToolExecutionResult(
            tool_name=tool_name,
            success=False,
            error=combined_text or f"MCP tool '{tool_name}' returned an error.",
        )

    structured = getattr(result, "structured_content", None)
    if structured is not None:
        data: dict[str, Any] | list[Any]
        if isinstance(structured, (dict, list)):
            data = structured
        else:
            data = {"value": structured}
        return ToolExecutionResult(
            tool_name=tool_name,
            success=True,
            data=data,
        )

    if combined_text:
        try:
            parsed = json.loads(combined_text)
        except json.JSONDecodeError:
            return ToolExecutionResult(
                tool_name=tool_name,
                success=True,
                data={"value": combined_text},
            )
        normalized = parsed if isinstance(parsed, (dict, list)) else {"value": parsed}
        return ToolExecutionResult(
            tool_name=tool_name,
            success=True,
            data=normalized,
        )

    return ToolExecutionResult(tool_name=tool_name, success=True, data={})


class LimitlessMcpClient:
    """Async context manager managing a stdio MCP server subprocess and ClientSession."""

    def __init__(self, server_params: StdioServerParameters) -> None:
        self.server_params = server_params
        self._exit_stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None

    async def __aenter__(self) -> "LimitlessMcpClient":
        stack = AsyncExitStack()
        try:
            read_stream, write_stream = await stack.enter_async_context(
                stdio_client(self.server_params)
            )
            session = await stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            await session.initialize()
        except Exception:
            await stack.aclose()
            raise

        self._exit_stack = stack
        self._session = session
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._exit_stack is not None:
            try:
                await self._exit_stack.aclose()
            finally:
                self._exit_stack = None
                self._session = None

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise RuntimeError(
                "LimitlessMcpClient must be used inside an 'async with' block."
            )
        return self._session

    async def list_tools(self) -> list[McpDiscoveredTool]:
        session = self._require_session()
        response = await session.list_tools()
        return [
            McpDiscoveredTool(
                name=tool.name,
                description=tool.description or "",
                input_schema=dict(
                    tool.input_schema
                    or {"type": "object", "properties": {}}
                ),
            )
            for tool in response.tools
        ]

    async def list_resources(self) -> list[types.Resource]:
        session = self._require_session()
        response = await session.list_resources()
        return list(response.resources)

    async def read_resource(self, uri: str) -> str:
        session = self._require_session()
        response = await session.read_resource(uri)
        parts: list[str] = []
        for item in response.contents:
            text_val = getattr(item, "text", None)
            if isinstance(text_val, str):
                parts.append(text_val)
        return "\n".join(parts)

    async def get_prompt(
        self,
        name: str,
        arguments: dict[str, str] | None = None,
    ) -> types.GetPromptResult:
        session = self._require_session()
        return await session.get_prompt(name, arguments or {})

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> ToolExecutionResult:
        session = self._require_session()
        try:
            raw_result = await session.call_tool(name, arguments or {})
        except MCPError as exc:
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=str(exc),
            )
        except Exception as exc:
            logger.exception("MCP transport failure while calling '%s'", name)
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                error=f"MCP call failed for '{name}': {exc}",
            )

        return call_result_to_tool_execution_result(name, raw_result)


async def _run_mcp_deterministic_fallback(
    *,
    mcp_client: LimitlessMcpClient,
    existing_trace: list[ToolCallTrace] | None = None,
    reason: str | None = None,
) -> AssistantTurnOutcome:
    traces = list(existing_trace or [])
    fallback_iteration = (traces[-1].iteration + 1) if traces else 1

    for tool_name, raw_args in (
        ("get_revision_plan", {"limit": 3}),
        ("list_study_tasks", {}),
    ):
        res = await mcp_client.call_tool(tool_name, raw_args)
        traces.append(
            ToolCallTrace(
                iteration=fallback_iteration,
                tool_name=res.tool_name,
                args=raw_args,
                success=res.success,
                error=res.error,
                data=res.data,
            )
        )

    note = (
        "Running in deterministic offline MCP study-coach mode (grounded over stdio JSON-RPC)."
        if not reason
        else "Live Gemini MCP tool loop unavailable; grounded summary from MCP study data:"
    )
    return AssistantTurnOutcome(
        answer=_summarize_tool_traces(traces, fallback_note=note),
        source="deterministic_fallback",
        iterations_used=fallback_iteration,
        tool_trace=traces,
    )


async def run_mcp_tool_loop(
    *,
    user_message: str,
    mcp_client: LimitlessMcpClient,
    model_client: ToolCallingModelClient | None,
    max_iterations: int = 5,
) -> AssistantTurnOutcome:
    """Discover tools over MCP stdio and drive a bounded multi-turn LLM tool loop."""
    if max_iterations < 1:
        raise ValueError("max_iterations must be at least 1.")

    if model_client is None:
        return await _run_mcp_deterministic_fallback(mcp_client=mcp_client)

    discovered_tools = await mcp_client.list_tools()
    wrapped_prompt = f"<student_message>\n{user_message.strip()}\n</student_message>"
    history: list[ConversationMessage] = [
        ConversationMessage(role="user", text=wrapped_prompt)
    ]
    tool_trace: list[ToolCallTrace] = []

    for iteration in range(1, max_iterations + 1):
        try:
            turn = model_client.generate_turn(
                history=history,
                tools=discovered_tools,  # type: ignore[arg-type]
                system_instruction=ASSISTANT_SYSTEM_INSTRUCTION,
            )
        except (LLMConfigurationError, LLMServiceError) as exc:
            logger.warning(
                "Falling back from Gemini MCP tool loop on iteration %d: %s",
                iteration,
                exc,
            )
            return await _run_mcp_deterministic_fallback(
                mcp_client=mcp_client,
                existing_trace=tool_trace,
                reason=str(exc),
            )

        if not turn.tool_calls:
            return AssistantTurnOutcome(
                answer=turn.text or "Here is what I found via MCP in your study workspace.",
                source="gemini_tools",
                iterations_used=iteration,
                tool_trace=tool_trace,
            )

        history.append(
            ConversationMessage(
                role="model",
                text=turn.text,
                tool_calls=turn.tool_calls,
                raw_content=turn.raw_content,
            )
        )

        turn_results: list[ToolExecutionResult] = []
        for call in turn.tool_calls:
            res = await mcp_client.call_tool(call.name, call.args)
            turn_results.append(res)
            tool_trace.append(
                ToolCallTrace(
                    iteration=iteration,
                    tool_name=call.name,
                    args=call.args,
                    success=res.success,
                    error=res.error,
                    data=res.data,
                )
            )

        history.append(
            ConversationMessage(
                role="tool",
                tool_results=turn_results,
            )
        )

    return AssistantTurnOutcome(
        answer=_summarize_tool_traces(tool_trace, max_reached=True),
        source="gemini_tools",
        iterations_used=max_iterations,
        tool_trace=tool_trace,
    )
