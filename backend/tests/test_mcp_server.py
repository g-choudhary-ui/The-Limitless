import asyncio
from collections.abc import Generator
import json
import os
import uuid

from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
import pytest

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import SessionLocal, engine
from app.mcp.server import mcp
from app.models import LearnerProfile, User


@pytest.fixture
def two_mcp_students() -> Generator[tuple[User, User], None, None]:
    """Create two committed test students for real SessionLocal() MCP calls and clean up after."""
    db = SessionLocal()
    student_a_id: uuid.UUID | None = None
    student_b_id: uuid.UUID | None = None
    try:
        seed_curriculum(db)
        student_a = User(
            email=f"mcp_a_{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("StrongPass123!"),
            full_name="MCP Student Alpha",
        )
        student_b = User(
            email=f"mcp_b_{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("StrongPass123!"),
            full_name="MCP Student Beta",
        )
        db.add_all([student_a, student_b])
        db.flush()
        db.add_all(
            [
                LearnerProfile(
                    user_id=student_a.id,
                    preferred_format="visual_diagram",
                    goals=["Master BSTs"],
                ),
                LearnerProfile(
                    user_id=student_b.id,
                    preferred_format="worked_example",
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


def _parse_tool_result_json(call_result) -> object:
    assert call_result.is_error is False
    assert call_result.content
    raw_text = call_result.content[0].text
    return json.loads(raw_text)


def test_stdout_hygiene_and_default_echo_disabled() -> None:
    assert get_settings().SQLALCHEMY_ECHO is False
    assert engine.echo is False
    assert os.environ.get("TQDM_DISABLE") == "1"


def test_mcp_server_registers_all_primitives_without_tenant_leak() -> None:
    tools = asyncio.run(mcp.list_tools())
    tool_names = {tool.name for tool in tools}
    assert tool_names == {
        "get_learning_path",
        "get_revision_plan",
        "get_skills_radar",
        "search_study_materials",
        "create_study_task",
        "list_study_tasks",
    }

    for tool in tools:
        serialized = json.dumps(tool.input_schema).lower()
        assert "user_id" not in serialized, f"Leaked user_id in MCP tool {tool.name}"
        assert '"db"' not in serialized, f"Leaked db in MCP tool {tool.name}"

    resources = asyncio.run(mcp.list_resources())
    resource_uris = {str(res.uri) for res in resources}
    assert resource_uris == {
        "limitless://curriculum/skills",
        "limitless://student/summary",
    }

    prompts = asyncio.run(mcp.list_prompts())
    assert [prompt.name for prompt in prompts] == ["study_coaching_review"]


def test_mcp_resources_and_prompts_live(
    two_mcp_students: tuple[User, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    student_a, _ = two_mcp_students
    monkeypatch.setenv("LIMITLESS_MCP_USER_ID", str(student_a.id))
    monkeypatch.delenv("LIMITLESS_MCP_USER_EMAIL", raising=False)

    skills_contents = list(asyncio.run(mcp.read_resource("limitless://curriculum/skills")))
    skills_data = json.loads(skills_contents[0].content)
    assert isinstance(skills_data, list)
    assert any(item["id"] == "bst_invariants" for item in skills_data)

    summary_contents = list(asyncio.run(mcp.read_resource("limitless://student/summary")))
    summary_data = json.loads(summary_contents[0].content)
    assert summary_data["full_name"] == "MCP Student Alpha"
    assert summary_data["preferred_format"] == "visual_diagram"
    assert summary_data["task_stats"]["total"] == 0

    prompt_result = asyncio.run(
        mcp.get_prompt("study_coaching_review", {"goal": "BST & Recursion"})
    )
    assert prompt_result.messages
    assert "BST & Recursion" in prompt_result.messages[0].content.text


def test_mcp_call_tools_end_to_end_and_error_handling(
    two_mcp_students: tuple[User, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    student_a, _ = two_mcp_students
    monkeypatch.setenv("LIMITLESS_MCP_USER_ID", str(student_a.id))
    monkeypatch.delenv("LIMITLESS_MCP_USER_EMAIL", raising=False)

    created = asyncio.run(
        mcp.call_tool(
            "create_study_task",
            {
                "title": "Practice BST invariants via MCP",
                "duration_minutes": 30,
                "skill_id": "bst_invariants",
                "goal_label": "Algorithms",
            },
        )
    )
    created_data = _parse_tool_result_json(created)
    assert isinstance(created_data, dict)
    assert created_data["title"] == "Practice BST invariants via MCP"
    assert created_data["duration_minutes"] == 30

    listed = asyncio.run(mcp.call_tool("list_study_tasks", {}))
    listed_data = _parse_tool_result_json(listed)
    assert isinstance(listed_data, dict)
    assert listed_data["count"] == 1
    assert listed_data["tasks"][0]["title"] == "Practice BST invariants via MCP"

    rev = asyncio.run(mcp.call_tool("get_revision_plan", {"limit": 3}))
    rev_data = _parse_tool_result_json(rev)
    assert isinstance(rev_data, dict)
    assert len(rev_data["recommendations"]) == 3
    assert rev_data["mastery_source"] in ("dkt_lstm", "heuristic")

    path = asyncio.run(mcp.call_tool("get_learning_path", {}))
    path_data = _parse_tool_result_json(path)
    assert isinstance(path_data, dict)
    assert len(path_data["stages"]) == 6

    with pytest.raises(ToolError) as exc_info:
        asyncio.run(
            mcp.call_tool(
                "create_study_task",
                {"title": "Bad duration", "duration_minutes": -10},
            )
        )
    assert not isinstance(exc_info.value, UnexpectedToolError)


def test_mcp_multi_user_isolation(
    two_mcp_students: tuple[User, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    student_a, student_b = two_mcp_students

    monkeypatch.setenv("LIMITLESS_MCP_USER_ID", str(student_a.id))
    monkeypatch.delenv("LIMITLESS_MCP_USER_EMAIL", raising=False)
    asyncio.run(
        mcp.call_tool(
            "create_study_task",
            {"title": "Alpha private study block", "duration_minutes": 25},
        )
    )

    # Switch trusted MCP identity to Student B via email lookup
    monkeypatch.delenv("LIMITLESS_MCP_USER_ID", raising=False)
    monkeypatch.setenv("LIMITLESS_MCP_USER_EMAIL", student_b.email)

    listed_b = asyncio.run(mcp.call_tool("list_study_tasks", {}))
    listed_b_data = _parse_tool_result_json(listed_b)
    assert listed_b_data == {"tasks": [], "count": 0}
