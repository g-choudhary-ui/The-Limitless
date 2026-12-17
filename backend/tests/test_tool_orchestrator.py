from collections.abc import Generator
from types import SimpleNamespace
import uuid

from fastapi.testclient import TestClient
from google.genai import errors, types
import pytest
from sqlalchemy.orm import Session

from app.api.deps import (
    get_dkt_estimator,
    get_optional_llm_client,
    get_optional_tool_client,
)
from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError
from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.dkt.predictor import HeuristicMasteryEstimator
from app.main import create_app
from app.models import LearnerProfile, StudyTask, User
from app.tools import (
    ConversationMessage,
    GeminiToolModelClient,
    ModelTurnResult,
    ToolCallRequest,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionResult,
    build_default_tool_registry,
    run_manual_tool_loop,
)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each orchestrator test inside a rolled-back PostgreSQL transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        seed_curriculum(session)
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def _create_user(db: Session, label: str) -> User:
    user = User(
        email=f"orch_{label}_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name=f"Orch {label}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format="worked_example"))
    db.flush()
    return user


class ScriptedToolModelClient:
    """Scripted multi-turn test double recording every conversation snapshot."""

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


def test_manual_loop_four_turn_self_correction(db_session: Session) -> None:
    user = _create_user(db_session, "self_correct")
    registry = build_default_tool_registry()
    ctx = ToolExecutionContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )

    def scripted_turns(turn_idx: int, history: list[ConversationMessage]) -> ModelTurnResult:
        if turn_idx == 1:
            assert "<student_message>" in (history[0].text or "")
            return ModelTurnResult(tool_calls=[ToolCallRequest(name="get_skills_radar", args={})])
        if turn_idx == 2:
            return ModelTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        name="create_study_task",
                        args={"title": "Fix BST intervals", "duration_minutes": -50},
                    )
                ]
            )
        if turn_idx == 3:
            last_tool_msg = history[-1]
            assert last_tool_msg.role == "tool"
            assert len(last_tool_msg.tool_results) == 1
            assert last_tool_msg.tool_results[0].success is False
            assert "Invalid arguments" in (last_tool_msg.tool_results[0].error or "")
            return ModelTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        name="create_study_task",
                        args={
                            "title": "Fix BST intervals",
                            "duration_minutes": 20,
                            "skill_id": "bst_invariants",
                        },
                    )
                ]
            )
        return ModelTurnResult(text="Scheduled a 20-minute BST intervals review task for you.")

    model_client = ScriptedToolModelClient(scripted_turns)
    outcome = run_manual_tool_loop(
        user_message="Check my skills and schedule BST practice.",
        ctx=ctx,
        registry=registry,
        model_client=model_client,
        max_iterations=5,
    )

    assert outcome.source == "gemini_tools"
    assert outcome.iterations_used == 4
    assert "20-minute BST intervals" in outcome.answer
    assert len(outcome.tool_trace) == 3
    assert outcome.tool_trace[0].success is True
    assert outcome.tool_trace[1].success is False
    assert outcome.tool_trace[2].success is True

    saved_tasks = db_session.query(StudyTask).filter(StudyTask.user_id == user.id).all()
    assert len(saved_tasks) == 1
    assert saved_tasks[0].duration_minutes == 20
    assert saved_tasks[0].skill_id == "bst_invariants"


def test_parallel_tool_calls_batched_in_single_tool_turn(db_session: Session) -> None:
    user = _create_user(db_session, "parallel")
    registry = build_default_tool_registry()
    ctx = ToolExecutionContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )

    def scripted_turns(turn_idx: int, history: list[ConversationMessage]) -> ModelTurnResult:
        if turn_idx == 1:
            return ModelTurnResult(
                tool_calls=[
                    ToolCallRequest(name="get_learning_path", args={}),
                    ToolCallRequest(name="get_revision_plan", args={"limit": 2}),
                ]
            )
        tool_messages = [m for m in history if m.role == "tool"]
        assert len(tool_messages) == 1
        assert len(tool_messages[0].tool_results) == 2
        return ModelTurnResult(text="Combined your learning path and top 2 revision targets.")

    model_client = ScriptedToolModelClient(scripted_turns)
    outcome = run_manual_tool_loop(
        user_message="Show my path and top revisions.",
        ctx=ctx,
        registry=registry,
        model_client=model_client,
        max_iterations=5,
    )

    assert outcome.source == "gemini_tools"
    assert outcome.iterations_used == 2
    assert len(outcome.tool_trace) == 2
    assert [t.tool_name for t in outcome.tool_trace] == [
        "get_learning_path",
        "get_revision_plan",
    ]


def test_max_iterations_infinite_loop_guard(db_session: Session) -> None:
    user = _create_user(db_session, "loop_guard")
    registry = build_default_tool_registry()
    ctx = ToolExecutionContext(db=db_session, user_id=user.id)

    def endless_tool_caller(_turn_idx: int, _history: list[ConversationMessage]) -> ModelTurnResult:
        return ModelTurnResult(tool_calls=[ToolCallRequest(name="get_skills_radar", args={})])

    model_client = ScriptedToolModelClient(endless_tool_caller)
    outcome = run_manual_tool_loop(
        user_message="Keep looping forever.",
        ctx=ctx,
        registry=registry,
        model_client=model_client,
        max_iterations=3,
    )

    assert len(model_client.calls) == 3
    assert outcome.iterations_used == 3
    assert len(outcome.tool_trace) == 3
    assert outcome.source == "gemini_tools"
    assert "step limit" in outcome.answer.lower()


def test_gemini_tool_adapter_sdk_translation_and_errors() -> None:
    registry = build_default_tool_registry()
    tools = registry.list_tools()
    settings = Settings(
        DATABASE_URL="postgresql+psycopg2://u:p@localhost:5432/db",
        JWT_SECRET_KEY="a_very_secure_secret_key",
        GEMINI_API_KEY="test-key-for-mock",
        LLM_MAX_RETRIES=2,
        LLM_RETRY_BASE_SECONDS=0.1,
    )

    recorded_calls: list[dict] = []
    attempts = {"count": 0}

    class FakeModelsAPI:
        def generate_content(self, *, model, contents, config):
            recorded_calls.append({"model": model, "contents": contents, "config": config})
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise errors.APIError(429, {"error": {"message": "Rate limited"}})

            fn_call = SimpleNamespace(name="get_revision_plan", args={"limit": 2})
            raw_content = types.Content(
                role="model",
                parts=[types.Part.from_function_call(name="get_revision_plan", args={"limit": 2})],
            )
            return SimpleNamespace(
                function_calls=[fn_call],
                candidates=[SimpleNamespace(content=raw_content)],
            )

    sleeps: list[float] = []
    adapter = GeminiToolModelClient(
        settings=settings,
        client=SimpleNamespace(models=FakeModelsAPI()),
        sleep_fn=sleeps.append,
    )

    raw_thought_content = types.Content(
        role="model",
        parts=[
            types.Part.from_function_call(name="get_learning_path", args={}),
            types.Part.from_function_call(name="get_skills_radar", args={}),
        ],
    )
    history = [
        ConversationMessage(role="user", text="<student_message>Help me plan</student_message>"),
        ConversationMessage(
            role="model",
            tool_calls=[
                ToolCallRequest(name="get_learning_path", args={}),
                ToolCallRequest(name="get_skills_radar", args={}),
            ],
            raw_content=raw_thought_content,
        ),
        ConversationMessage(
            role="tool",
            tool_results=[
                ToolExecutionResult(tool_name="get_learning_path", success=True, data={"stage": 1}),
                ToolExecutionResult(tool_name="get_skills_radar", success=True, data={"skills": []}),
            ],
        ),
    ]

    result = adapter.generate_turn(
        history=history,
        tools=tools,
        system_instruction="Be helpful.",
    )

    assert len(sleeps) == 1
    assert sleeps[0] == pytest.approx(0.1)
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "get_revision_plan"
    assert result.tool_calls[0].args == {"limit": 2}
    assert result.raw_content is not None

    sent_config = recorded_calls[0]["config"]
    assert sent_config.automatic_function_calling.disable is True
    assert len(sent_config.tools) == 1
    declared_names = {fd.name for fd in sent_config.tools[0].function_declarations}
    assert len(declared_names) == 6
    assert "create_study_task" in declared_names

    sent_contents = recorded_calls[0]["contents"]
    assert sent_contents[0].role == "user"
    assert sent_contents[1] is raw_thought_content
    assert sent_contents[2].role == "tool"
    assert len(sent_contents[2].parts) == 2

    # Permanent 401 auth error must NOT retry
    auth_sleeps: list[float] = []

    class AuthErrorModelsAPI:
        def generate_content(self, *, model, contents, config):
            del model, contents, config
            raise errors.APIError(401, {"error": {"message": "API_KEY_INVALID"}})

    auth_adapter = GeminiToolModelClient(
        settings=settings,
        client=SimpleNamespace(models=AuthErrorModelsAPI()),
        sleep_fn=auth_sleeps.append,
    )
    with pytest.raises(LLMConfigurationError):
        auth_adapter.generate_turn(history=[history[0]], tools=tools, system_instruction="sys")
    assert auth_sleeps == []


def test_assistant_chat_http_e2e_fallback_and_multi_user_isolation(db_session: Session) -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_optional_tool_client] = lambda: None
    app.dependency_overrides[get_optional_llm_client] = lambda: None
    app.dependency_overrides[get_dkt_estimator] = lambda: HeuristicMasteryEstimator()
    client = TestClient(app)

    unauth = client.post("/api/v1/assistant/chat", json={"message": "What should I study?"})
    assert unauth.status_code in (401, 403)

    def _register_and_login(tag: str) -> dict[str, str]:
        email = f"assist_{tag}_{uuid.uuid4().hex[:8]}@example.com"
        pw = "StrongPassword123!"
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": pw, "full_name": f"Student {tag}"},
        )
        assert reg.status_code == 201
        login = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
        assert login.status_code == 200
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    headers_a = _register_and_login("a")
    headers_b = _register_and_login("b")

    task_resp = client.post(
        "/api/v1/tasks",
        headers=headers_a,
        json={
            "title": "Review Recursion Base Cases",
            "duration_minutes": 25,
            "skill_id": "recursion_basics",
        },
    )
    assert task_resp.status_code == 201

    resp_a = client.post(
        "/api/v1/assistant/chat",
        headers=headers_a,
        json={"message": "What should I revise next?"},
    )
    assert resp_a.status_code == 200
    body_a = resp_a.json()
    assert body_a["source"] == "deterministic_fallback"
    assert [t["tool_name"] for t in body_a["tool_trace"]] == [
        "get_revision_plan",
        "list_study_tasks",
    ]
    tasks_trace_a = body_a["tool_trace"][1]["data"]
    assert isinstance(tasks_trace_a, list) and len(tasks_trace_a) == 1
    assert tasks_trace_a[0]["title"] == "Review Recursion Base Cases"

    resp_b = client.post(
        "/api/v1/assistant/chat",
        headers=headers_b,
        json={"message": "Show my study tasks."},
    )
    assert resp_b.status_code == 200
    body_b = resp_b.json()
    assert body_b["source"] == "deterministic_fallback"
    assert body_b["tool_trace"][1]["data"] == []
