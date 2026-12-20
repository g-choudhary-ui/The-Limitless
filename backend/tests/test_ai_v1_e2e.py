from collections.abc import Generator
from typing import Any, TypeVar
import uuid

from fastapi.testclient import TestClient
from pydantic import BaseModel
import pytest
from sqlalchemy.orm import Session

from app.api.deps import get_dkt_estimator, get_optional_llm_client
from app.core.config import Settings
from app.core.exceptions import LLMServiceError
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.dkt.predictor import HeuristicMasteryEstimator
from app.llm.base import StructuredGenerationResult
from app.llm.gemini_client import GeminiStructuredClient
from app.main import create_app
from app.models import StudentInteraction, UserSkillState
from app.schemas.ai import (
    AdaptiveExplanationAIOut,
    ExpressionEvalAIOut,
    GeneratedQuestionAIOut,
    GeneratedQuestionOption,
)

T = TypeVar("T", bound=BaseModel)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each E2E test inside a rolled-back outer PostgreSQL transaction."""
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


class MockRouterLLMClient:
    """Test double returning schema-matched AI responses for each endpoint."""

    def generate_structured(
        self,
        *,
        prompt: str,
        response_model: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
    ) -> StructuredGenerationResult[T]:
        if response_model is ExpressionEvalAIOut:
            payload: BaseModel = ExpressionEvalAIOut(
                conceptual_score=86,
                clarity_score=62,
                structure_score=65,
                diagnosis="expression_difficulty",
                diagnosis_explanation="Good core intuition; tighten technical terminology.",
                strengths=["Captured ancestor range constraint"],
                missing_key_points=["Explicit min/max interval notation"],
                refined_version="Each BST node must satisfy ancestor-inherited (min, max) bounds.",
                recommended_exercise="State the invariant cleanly in 20 seconds.",
            )
        elif response_model is AdaptiveExplanationAIOut:
            payload = AdaptiveExplanationAIOut(
                title="Visualizing Base Cases in Recursion",
                format_used="visual_diagram",
                core_intuition="Every recursive chain needs a stopping wall before stack overflow.",
                tailored_walkthrough="f(3) -> f(2) -> f(1) -> [BASE WALL: return 1]",
                common_trap_warning="Checking n == 1 fails if callers pass n <= 0.",
                quick_check_question="What happens if f(n - 2) starts at n = 2 with base case n == 1?",
            )
        elif response_model is GeneratedQuestionAIOut:
            payload = GeneratedQuestionAIOut(
                prompt="Given `def f(n): return 1 if n == 1 else n * f(n - 1)`, what happens for `f(0)`?",
                concept_tested="Recursive base case reachability",
                difficulty="medium",
                options=[
                    GeneratedQuestionOption(
                        id="A",
                        text="Returns 0 immediately.",
                        is_correct=False,
                        misconception="false_zero_base_case",
                        feedback="0 does not match `n == 1`.",
                    ),
                    GeneratedQuestionOption(
                        id="B",
                        text="Recurses infinitely downward until RecursionError.",
                        is_correct=True,
                        misconception=None,
                        feedback="Correct! Decrementing past 1 skips the base case forever.",
                    ),
                    GeneratedQuestionOption(
                        id="C",
                        text="Returns 1 safely.",
                        is_correct=False,
                        misconception="inequality_assumption",
                        feedback="The condition checks `n == 1`, not `n <= 1`.",
                    ),
                    GeneratedQuestionOption(
                        id="D",
                        text="Raises SyntaxError at import time.",
                        is_correct=False,
                        misconception="syntax_vs_runtime",
                        feedback="The function is syntactically valid Python.",
                    ),
                ],
            )
        else:
            raise AssertionError(f"Unexpected response_model: {response_model}")

        return StructuredGenerationResult(
            data=payload,  # type: ignore[arg-type]
            model="gemini-3.5-flash-lite",
            latency_ms=115,
            total_tokens=220,
        )


class Failing429LLMClient:
    """Simulates a 429 quota exhaustion failure from Gemini."""

    def generate_structured(self, **_kwargs: Any) -> Any:
        raise LLMServiceError("429 RESOURCE_EXHAUSTED")


def _register_and_login(client: TestClient) -> dict[str, str]:
    email = f"ai.student.{uuid.uuid4().hex[:8]}@limitless.test"
    password = "StrongStudentPass123!"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "AI Student"},
    )
    assert reg.status_code == 201
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_get_optional_llm_client_dependency() -> None:
    """get_optional_llm_client returns None when key is blank and GeminiStructuredClient when set."""
    blank_settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://postgres:password@localhost:5432/limitless",
        JWT_SECRET_KEY="a_very_secure_secret_key_123",
        GEMINI_API_KEY="   ",
    )
    assert get_optional_llm_client(blank_settings) is None

    valid_settings = blank_settings.model_copy(update={"GEMINI_API_KEY": "valid-test-key-123"})
    client = get_optional_llm_client(valid_settings)
    assert isinstance(client, GeminiStructuredClient)


def test_ai_endpoints_auth_and_missing_skill_guards(db_session: Session) -> None:
    """Unauthenticated requests get 401 and missing skills return 404."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_optional_llm_client] = lambda: MockRouterLLMClient()
    app.dependency_overrides[get_dkt_estimator] = lambda: HeuristicMasteryEstimator()
    client = TestClient(app)

    assert (
        client.post(
            "/api/v1/ai/evaluate-expression",
            json={"skill_id": "bst_invariants", "explanation": "Left side smaller than root"},
        ).status_code
        == 401
    )
    assert (
        client.post("/api/v1/ai/explain-misconception", json={"skill_id": "bst_invariants"}).status_code
        == 401
    )
    assert (
        client.post("/api/v1/ai/generate-question", json={"skill_id": "recursion_basics"}).status_code
        == 401
    )

    headers = _register_and_login(client)
    assert (
        client.post(
            "/api/v1/ai/evaluate-expression",
            headers=headers,
            json={"skill_id": "nonexistent", "explanation": "Some explanation text"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/ai/explain-misconception",
            headers=headers,
            json={"skill_id": "nonexistent"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/ai/generate-question",
            headers=headers,
            json={"skill_id": "nonexistent"},
        ).status_code
        == 404
    )


def test_ai_live_flow_question_persistence_and_assessment_submission(
    db_session: Session,
) -> None:
    """Mocked live Gemini flow persists generated MCQ without answer-key leaks and lets student solve it."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_optional_llm_client] = lambda: MockRouterLLMClient()
    app.dependency_overrides[get_dkt_estimator] = lambda: HeuristicMasteryEstimator()
    client = TestClient(app)
    headers = _register_and_login(client)

    # Set preferred_format="visual_diagram" via onboarding
    onb = client.put(
        "/api/v1/profile/onboarding",
        headers=headers,
        json={"preferred_format": "visual_diagram", "goals": ["Master Recursion"]},
    )
    assert onb.status_code == 200

    # 1. evaluate-expression
    eval_resp = client.post(
        "/api/v1/ai/evaluate-expression",
        headers=headers,
        json={
            "skill_id": "bst_invariants",
            "explanation": "Left side stays smaller than root top number, right is bigger.",
            "style": "interview",
        },
    )
    assert eval_resp.status_code == 200
    eval_body = eval_resp.json()
    assert eval_body["meta"]["mode"] == "live_gemini"
    assert eval_body["meta"]["model"] == "gemini-3.5-flash-lite"
    assert eval_body["meta"]["total_tokens"] == 220
    assert eval_body["evaluation"]["diagnosis"] == "expression_difficulty"

    # 2. explain-misconception
    exp_resp = client.post(
        "/api/v1/ai/explain-misconception",
        headers=headers,
        json={"skill_id": "recursion_basics"},
    )
    assert exp_resp.status_code == 200
    exp_body = exp_resp.json()
    assert exp_body["meta"]["mode"] == "live_gemini"
    assert exp_body["explanation"]["format_used"] == "visual_diagram"

    # 3. generate-question -> persisted to DB + stripped QuestionOut
    gen_resp = client.post(
        "/api/v1/ai/generate-question",
        headers=headers,
        json={"skill_id": "recursion_basics", "difficulty": "medium"},
    )
    assert gen_resp.status_code == 201
    gen_body = gen_resp.json()
    assert gen_body["meta"]["mode"] == "live_gemini"
    q_out = gen_body["question"]
    assert q_out["id"].startswith("ai_")
    assert q_out["question_type"] == "ai_generated"
    assert len(q_out["options"]) == 4
    for opt in q_out["options"]:
        assert set(opt.keys()) == {"id", "text"}
        assert "is_correct" not in opt
        assert "misconception" not in opt
        assert "feedback" not in opt

    # 4. Appears in GET /skills/recursion_basics/questions
    list_q = client.get("/api/v1/skills/recursion_basics/questions", headers=headers)
    assert list_q.status_code == 200
    assert any(item["id"] == q_out["id"] for item in list_q.json())

    # 5. Submittable via POST /assessments/submit (Option B is correct in MockRouterLLMClient)
    sub = client.post(
        "/api/v1/assessments/submit",
        headers=headers,
        json={
            "skill_id": "recursion_basics",
            "question_id": q_out["id"],
            "selected_option_id": "B",
            "confidence_level": "high",
            "time_spent_ms": 6200,
        },
    )
    assert sub.status_code == 200
    assert sub.json()["is_correct"] is True
    assert sub.json()["updated_mastery_score"] == 70.0
    assert sub.json()["mastery_source"] == "heuristic"

    assert db_session.query(StudentInteraction).filter(StudentInteraction.question_id == q_out["id"]).count() == 1
    assert db_session.query(UserSkillState).filter(UserSkillState.skill_id == "recursion_basics").count() == 1


@pytest.mark.parametrize(
    "llm_override",
    [
        lambda: None,
        lambda: Failing429LLMClient(),
    ],
)
def test_ai_fallback_resilience_on_missing_key_and_429_outage(
    db_session: Session,
    llm_override,
) -> None:
    """Missing key or 429 outage degrades gracefully with mode='deterministic_fallback' instead of 500."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_optional_llm_client] = llm_override
    client = TestClient(app)
    headers = _register_and_login(client)

    eval_resp = client.post(
        "/api/v1/ai/evaluate-expression",
        headers=headers,
        json={
            "skill_id": "bst_invariants",
            "explanation": "Left subtree stays below ancestor root bounds.",
        },
    )
    assert eval_resp.status_code == 200
    assert eval_resp.json()["meta"]["mode"] == "deterministic_fallback"
    assert eval_resp.json()["meta"]["model"] == "deterministic-fallback"
    assert eval_resp.json()["meta"]["latency_ms"] == 0

    exp_resp = client.post(
        "/api/v1/ai/explain-misconception",
        headers=headers,
        json={"skill_id": "bst_invariants"},
    )
    assert exp_resp.status_code == 200
    assert exp_resp.json()["meta"]["mode"] == "deterministic_fallback"

    gen_resp = client.post(
        "/api/v1/ai/generate-question",
        headers=headers,
        json={"skill_id": "recursion_basics", "difficulty": "easy"},
    )
    assert gen_resp.status_code == 201
    gen_body = gen_resp.json()
    assert gen_body["meta"]["mode"] == "deterministic_fallback"
    q_id = gen_body["question"]["id"]
    for opt in gen_body["question"]["options"]:
        assert set(opt.keys()) == {"id", "text"}

    # Fallback generated question is also persisted and submittable!
    sub = client.post(
        "/api/v1/assessments/submit",
        headers=headers,
        json={
            "skill_id": "recursion_basics",
            "question_id": q_id,
            "selected_option_id": "A",
        },
    )
    assert sub.status_code == 200
    assert sub.json()["is_correct"] is True


def test_global_llm_service_error_handler_returns_503() -> None:
    """create_app maps unhandled LLMServiceError globally to 503 Service Unavailable."""
    app = create_app()

    @app.get("/_test_llm_503")
    def _boom() -> None:
        raise LLMServiceError("Upstream Gemini unavailable")

    client = TestClient(app)
    resp = client.get("/_test_llm_503")
    assert resp.status_code == 503
    assert "Upstream Gemini unavailable" in resp.json()["detail"]
