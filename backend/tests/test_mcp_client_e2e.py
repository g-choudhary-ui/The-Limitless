import asyncio
from collections.abc import Generator
import json
import uuid

from mcp import types
import pytest

from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import SessionLocal
from app.mcp import (
    LimitlessMcpClient,
    McpDiscoveredTool,
    build_limitless_server_params,
    call_result_to_tool_execution_result,
    run_mcp_tool_loop,
)
from app.models import LearnerProfile, StudyTask, User
from app.tools import (
    ConversationMessage,
    GeminiToolModelClient,
    ModelTurnResult,
    ToolCallRequest,
    ToolDefinition,
)


@pytest.fixture
def two_stdio_students() -> Generator[tuple[User, User], None, None]:
    """Create two committed PostgreSQL students for real child-process stdio MCP E2E tests."""
    db = SessionLocal()
    student_a_id: uuid.UUID | None = None
    student_b_id: uuid.UUID | None = None
    try:
        seed_curriculum(db)
        student_a = User(
            email=f"stdio_a_{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("StrongPass123!"),
            full_name="Stdio Student Alpha",
        )
        student_b = User(
            email=f"stdio_b_{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("StrongPass123!"),
            full_name="Stdio Student Beta",
        )
        db.add_all([student_a, student_b])
        db.flush()
        db.add_all(
            [
                LearnerProfile(
                    user_id=student_a.id,
                    preferred_format="worked_example",
                    goals=["Master BSTs"],
                ),
                LearnerProfile(
                    user_id=student_b.id,
                    preferred_format="visual_diagram",
                    goals=["Master DP"],
                ),
            ]
        )
        db.commit()
        db.refresh(student_a)
        db.refresh(student_b)
        student_a_id = student_a.id
        student_b_id = student_b.id
        yield student_a, student_b
    finally:
        for uid in (student_a_id, student_b_id):
            if uid is not None:
                user_obj = db.get(User, uid)
                if user_obj is not None:
                    db.delete(user_obj)
        db.commit()
        db.close()


class ScriptedToolModelClient:
    """Deterministic multi-turn model stub compatible with McpDiscoveredTool."""

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[list[ConversationMessage]] = []

    def generate_turn(
        self,
        history: list[ConversationMessage],
        tools: list[ToolDefinition],
        system_instruction: str,
    ) -> ModelTurnResult:
        del tools, system_instruction
        snapshot = [msg.model_copy(deep=True) for msg in history]
        self.calls.append(snapshot)
        return self._handler(len(self.calls), snapshot)


def test_call_result_translation_and_gemini_schema_compatibility() -> None:
    err_res = call_result_to_tool_execution_result(
        "create_study_task",
        types.CallToolResult(
            is_error=True,
            content=[types.TextContent(type="text", text="Invalid duration")],
        ),
    )
    assert err_res.success is False
    assert err_res.error == "Invalid duration"

    struct_res = call_result_to_tool_execution_result(
        "get_skills_radar",
        types.CallToolResult(
            is_error=False,
            structured_content={"skills": [{"id": "bst_invariants"}]},
            content=[],
        ),
    )
    assert struct_res.success is True
    assert struct_res.data == {"skills": [{"id": "bst_invariants"}]}

    json_res = call_result_to_tool_execution_result(
        "list_study_tasks",
        types.CallToolResult(
            is_error=False,
            content=[types.TextContent(type="text", text='{"tasks": [], "count": 0}')],
        ),
    )
    assert json_res.success is True
    assert json_res.data == {"tasks": [], "count": 0}

    scalar_res = call_result_to_tool_execution_result(
        "ping",
        types.CallToolResult(
            is_error=False,
            content=[types.TextContent(type="text", text="pong")],
        ),
    )
    assert scalar_res.success is True
    assert scalar_res.data == {"value": "pong"}

    discovered = [
        McpDiscoveredTool(
            name="get_revision_plan",
            description="Get revision plan",
            input_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
            },
        )
    ]
    sdk_tools = GeminiToolModelClient._build_tools(discovered)  # type: ignore[arg-type]
    assert len(sdk_tools) == 1
    assert sdk_tools[0].function_declarations[0].name == "get_revision_plan"


def test_live_stdio_handshake_discovery_resources_and_prompt(
    two_stdio_students: tuple[User, User],
) -> None:
    student_a, _ = two_stdio_students
    params = build_limitless_server_params(user_id=student_a.id)

    async def _run() -> None:
        async with LimitlessMcpClient(params) as client:
            tools = await client.list_tools()
            assert {t.name for t in tools} == {
                "get_learning_path",
                "get_revision_plan",
                "get_skills_radar",
                "search_study_materials",
                "create_study_task",
                "list_study_tasks",
            }
            for tool in tools:
                serialized = json.dumps(tool.json_schema()).lower()
                assert "user_id" not in serialized
                assert '"db"' not in serialized

            resources = await client.list_resources()
            uris = {str(r.uri) for r in resources}
            assert uris == {
                "limitless://curriculum/skills",
                "limitless://student/summary",
            }

            skills_json = json.loads(
                await client.read_resource("limitless://curriculum/skills")
            )
            assert any(item["id"] == "bst_invariants" for item in skills_json)

            summary_json = json.loads(
                await client.read_resource("limitless://student/summary")
            )
            assert summary_json["full_name"] == "Stdio Student Alpha"

            prompt = await client.get_prompt(
                "study_coaching_review", {"goal": "Dynamic Programming"}
            )
            assert "Dynamic Programming" in prompt.messages[0].content.text

    asyncio.run(_run())


def test_run_mcp_tool_loop_four_turn_self_correction_over_stdio(
    two_stdio_students: tuple[User, User],
) -> None:
    student_a, _ = two_stdio_students
    params = build_limitless_server_params(user_id=student_a.id)

    def scripted_turns(turn_idx: int, history: list[ConversationMessage]) -> ModelTurnResult:
        if turn_idx == 1:
            assert "<student_message>" in (history[0].text or "")
            return ModelTurnResult(tool_calls=[ToolCallRequest(name="get_skills_radar", args={})])
        if turn_idx == 2:
            return ModelTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        name="create_study_task",
                        args={"title": "Subprocess BST drill", "duration_minutes": -25},
                    )
                ]
            )
        if turn_idx == 3:
            last_tool_msg = history[-1]
            assert last_tool_msg.role == "tool"
            assert last_tool_msg.tool_results[0].success is False
            assert last_tool_msg.tool_results[0].error
            return ModelTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        name="create_study_task",
                        args={
                            "title": "Subprocess BST drill",
                            "duration_minutes": 25,
                            "skill_id": "bst_invariants",
                        },
                    )
                ]
            )
        return ModelTurnResult(text="Created a 25-minute BST drill over MCP stdio.")

    async def _run():
        async with LimitlessMcpClient(params) as client:
            return await run_mcp_tool_loop(
                user_message="Check my skills and schedule BST practice.",
                mcp_client=client,
                model_client=ScriptedToolModelClient(scripted_turns),
                max_iterations=5,
            )

    outcome = asyncio.run(_run())
    assert outcome.source == "gemini_tools"
    assert outcome.iterations_used == 4
    assert [t.success for t in outcome.tool_trace] == [True, False, True]

    # Verify PostgreSQL persistence in a fresh parent session after subprocess exits.
    check_db = SessionLocal()
    try:
        tasks = check_db.query(StudyTask).filter(StudyTask.user_id == student_a.id).all()
        assert len(tasks) == 1
        assert tasks[0].title == "Subprocess BST drill"
        assert tasks[0].duration_minutes == 25
    finally:
        check_db.close()


def test_cross_user_isolation_and_offline_fallback_over_stdio(
    two_stdio_students: tuple[User, User],
) -> None:
    student_a, student_b = two_stdio_students
    params_a = build_limitless_server_params(user_id=student_a.id)
    params_b = build_limitless_server_params(user_email=student_b.email)

    async def _run():
        async with LimitlessMcpClient(params_a) as client_a:
            created = await client_a.call_tool(
                "create_study_task",
                {"title": "Alpha stdio private task", "duration_minutes": 20},
            )
            assert created.success is True

            offline_a = await run_mcp_tool_loop(
                user_message="Summarize my tasks and revision plan.",
                mcp_client=client_a,
                model_client=None,
            )
            assert offline_a.source == "deterministic_fallback"
            assert [t.tool_name for t in offline_a.tool_trace] == [
                "get_revision_plan",
                "list_study_tasks",
            ]
            assert offline_a.tool_trace[1].data == {
                "tasks": [created.data],
                "count": 1,
            }

        async with LimitlessMcpClient(params_b) as client_b:
            listed_b = await client_b.call_tool("list_study_tasks", {})
            assert listed_b.success is True
            assert listed_b.data == {"tasks": [], "count": 0}

    asyncio.run(_run())
