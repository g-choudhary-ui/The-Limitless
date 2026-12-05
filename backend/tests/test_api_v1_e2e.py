from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.main import create_app


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate the entire E2E test inside a rolled-back Postgres transaction."""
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


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Create full app via factory with get_db overridden to the isolated session."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    # Instantiate without context manager so lifespan doesn't bypass the savepoint override.
    test_client = TestClient(app)
    yield test_client
    app.dependency_overrides.clear()


def _register_and_login(client: TestClient, name: str) -> dict[str, str]:
    email = f"{name.lower().replace(' ', '.')}.{uuid.uuid4().hex[:8]}@limitless.test"
    password = "StrongStudentPass123!"

    reg_resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": name},
    )
    assert reg_resp.status_code == 201

    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_v1_multi_user_journey(client: TestClient) -> None:
    """Exercise full HTTP lifecycle: health, auth, onboarding, learn, planner, analytics, and isolation."""
    # 1. Health check
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    health_data = health.json()
    assert health_data["database_connected"] is True
    assert health_data["status"] == "healthy"

    # 2. Unauthenticated guard
    assert client.get("/api/v1/profile").status_code == 401

    # 3. Register & login Student A and Student B
    headers_a = _register_and_login(client, "Student A")
    headers_b = _register_and_login(client, "Student B")

    # 4. Student A updates onboarding
    onboarding = client.put(
        "/api/v1/profile/onboarding",
        headers=headers_a,
        json={
            "current_study": "Computer Science Sophomore",
            "goals": ["  Master BST Invariants  ", ""],
            "comfortable_subjects": ["Arrays"],
            "hard_topics": ["Trees", "DP"],
            "difficulty_type": "application",
            "preferred_format": "worked_example",
            "daily_study_hours": 2.0,
            "schedule_preference": "flexible",
            "planning_barriers": ["Unsure where to begin"],
            "academic_baseline": {"target_role": "SWE Intern"},
        },
    )
    assert onboarding.status_code == 200
    assert onboarding.json()["current_cycle_stage"] == 2
    assert onboarding.json()["goals"] == ["Master BST Invariants"]

    profile_get = client.get("/api/v1/profile", headers=headers_a)
    assert profile_get.status_code == 200
    assert profile_get.json()["current_study"] == "Computer Science Sophomore"

    # 5. Student A fetches BST questions and verifies secret answer keys are stripped
    skills_resp = client.get("/api/v1/skills", headers=headers_a)
    assert skills_resp.status_code == 200
    assert len(skills_resp.json()) == 4

    q_resp = client.get("/api/v1/skills/bst_invariants/questions", headers=headers_a)
    assert q_resp.status_code == 200
    questions = q_resp.json()
    assert len(questions) == 2
    for q in questions:
        for opt in q["options"]:
            assert set(opt.keys()) == {"id", "text"}
            assert "is_correct" not in opt
            assert "misconception" not in opt
            assert "feedback" not in opt

    # 6. Student A submits wrong diagnostic -> Stage 3, then right followup -> Stage 6
    wrong_sub = client.post(
        "/api/v1/assessments/submit",
        headers=headers_a,
        json={
            "skill_id": "bst_invariants",
            "question_id": "q_bst_1",
            "selected_option_id": "B",
            "confidence_level": "high",
            "time_spent_ms": 11000,
        },
    )
    assert wrong_sub.status_code == 200
    assert wrong_sub.json()["is_correct"] is False
    assert wrong_sub.json()["suggested_next_stage"] == 3

    right_sub = client.post(
        "/api/v1/assessments/submit",
        headers=headers_a,
        json={
            "skill_id": "bst_invariants",
            "question_id": "q_bst_followup",
            "selected_option_id": "A",
            "confidence_level": "medium",
            "time_spent_ms": 8500,
        },
    )
    assert right_sub.status_code == 200
    assert right_sub.json()["is_correct"] is True
    assert right_sub.json()["suggested_next_stage"] == 6

    path_resp = client.get("/api/v1/learning-path", headers=headers_a)
    assert path_resp.status_code == 200
    assert path_resp.json()["current_cycle_stage"] == 6

    # 7. Student A creates task (201), records barrier, logs strategy experiment (201), saves reflection (201)
    task_resp = client.post(
        "/api/v1/tasks",
        headers=headers_a,
        json={
            "title": "Trace Node 25 counter-example",
            "duration_minutes": 15,
            "skill_id": "bst_invariants",
            "goal_label": "Master BST Invariants",
        },
    )
    assert task_resp.status_code == 201
    task_a_id = task_resp.json()["id"]

    barrier_resp = client.post(
        f"/api/v1/tasks/{task_a_id}/barrier",
        headers=headers_a,
        json={"barrier_reason": "task_too_large"},
    )
    assert barrier_resp.status_code == 200
    assert barrier_resp.json()["status"] == "rescheduled"
    assert barrier_resp.json()["adjustment_suggested"] is not None

    exp_resp = client.post(
        "/api/v1/strategy-experiments",
        headers=headers_a,
        json={
            "skill_id": "bst_invariants",
            "strategy_type": "worked_example",
            "retention_score": 86.0,
            "clarity_rating": 5,
            "followup_correct": True,
            "notes": "Interval slicing diagram clicked immediately.",
        },
    )
    assert exp_resp.status_code == 201

    ref_resp = client.post(
        "/api/v1/reflections",
        headers=headers_a,
        json={
            "what_understood": "Left subtree nodes must stay below all ancestor upper bounds.",
            "what_helped": "Worked counter-example with node 25 under 20.",
            "best_approach": "worked_example",
            "next_step": "Code iterative range validator.",
        },
    )
    assert ref_resp.status_code == 201
    assert len(client.get("/api/v1/reflections", headers=headers_a).json()) == 1
    assert len(client.get("/api/v1/strategy-experiments", headers=headers_a).json()) == 1
    assert len(client.get("/api/v1/tasks", headers=headers_a).json()) == 1

    # 8. Student A analytics radar & overview
    radar_a = client.get("/api/v1/analytics/radar", headers=headers_a)
    assert radar_a.status_code == 200
    by_skill = {s["skill_id"]: s for s in radar_a.json()["skills"]}
    assert by_skill["bst_invariants"]["assessed"] is True
    assert by_skill["recursion_basics"]["assessed"] is False
    assert by_skill["dp_memoization"]["assessed"] is False
    assert by_skill["cache_invalidation"]["assessed"] is False

    overview_a = client.get("/api/v1/analytics/overview", headers=headers_a)
    assert overview_a.status_code == 200
    ov = overview_a.json()
    assert ov["total_interactions"] == 2
    assert ov["overall_accuracy"] == 50.0

    # 9. Cross-user HTTP isolation
    cross_patch = client.patch(
        f"/api/v1/tasks/{task_a_id}",
        headers=headers_b,
        json={"status": "completed"},
    )
    assert cross_patch.status_code == 404

    overview_b = client.get("/api/v1/analytics/overview", headers=headers_b)
    assert overview_b.status_code == 200
    assert overview_b.json()["total_interactions"] == 0

    # 10. Domain error mapping checks (404 & 400)
    assert client.get("/api/v1/skills/nonexistent/questions", headers=headers_a).status_code == 404
    bad_option = client.post(
        "/api/v1/assessments/submit",
        headers=headers_a,
        json={
            "skill_id": "bst_invariants",
            "question_id": "q_bst_1",
            "selected_option_id": "INVALID_OPT",
        },
    )
    assert bad_option.status_code == 400
