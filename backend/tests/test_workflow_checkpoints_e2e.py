from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.api.deps import (
    get_dkt_estimator,
    get_optional_llm_client,
    get_rag_embedder,
    get_vector_manager,
)
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.dkt.predictor import HeuristicMasteryEstimator
from app.main import create_app
from app.models import StudyTask
from app.rag.embeddings import l2_normalize
from app.rag.pipeline import UserVectorIndexManager
from app.workflows import PAUSE


class _FastDummyEmbedder:
    dimension = 3

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return l2_normalize(np.ones((len(texts), 3), dtype=np.float32))

    def embed_query(self, _text: str) -> np.ndarray:
        return l2_normalize(np.ones(3, dtype=np.float32))


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each workflow checkpoint E2E test inside a rolled-back outer transaction."""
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


def _build_client(db_session: Session, tmp_path) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_dkt_estimator] = lambda: HeuristicMasteryEstimator()
    app.dependency_overrides[get_optional_llm_client] = lambda: None
    app.dependency_overrides[get_rag_embedder] = lambda: _FastDummyEmbedder()
    app.dependency_overrides[get_vector_manager] = lambda: UserVectorIndexManager(base_dir=tmp_path)
    return TestClient(app)


def _register_and_login(client: TestClient, tag: str) -> dict[str, str]:
    email = f"wf_chk_{tag}_{uuid.uuid4().hex[:8]}@example.com"
    pw = "StrongPassword123!"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": pw, "full_name": f"WF Student {tag}"},
    )
    assert reg.status_code == 201
    login = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_hitl_pause_inspect_approve_resume_and_double_resume_conflict(
    db_session: Session, tmp_path
) -> None:
    client = _build_client(db_session, tmp_path)

    unauth = client.post("/api/v1/workflows/coach/start", json={})
    assert unauth.status_code in (401, 403)

    headers_a = _register_and_login(client, "alpha")
    headers_b = _register_and_login(client, "beta")

    # 1. Start with require_approval=True -> pauses cleanly before plan_next_step
    start_resp = client.post(
        "/api/v1/workflows/coach/start",
        headers=headers_a,
        json={"target_skill_id": "bst_invariants", "require_approval": True},
    )
    assert start_resp.status_code == 201
    started = start_resp.json()
    run_id = started["id"]

    assert started["status"] == "paused"
    assert started["current_node"] == PAUSE
    assert started["resume_node"] == "plan_next_step"
    assert started["steps_executed"] == 3
    assert started["state_json"]["node_history"] == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
    ]
    assert started["state_json"]["created_task"] is None
    assert db_session.query(StudyTask).count() == 0

    # 2. Inspect persisted checkpoint via GET endpoints
    get_resp = client.get(f"/api/v1/workflows/coach/{run_id}", headers=headers_a)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == run_id
    assert get_resp.json()["status"] == "paused"

    list_resp = client.get("/api/v1/workflows/coach", headers=headers_a)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    # 3. Cross-user isolation: Student B cannot GET or resume Student A's run
    other_get = client.get(f"/api/v1/workflows/coach/{run_id}", headers=headers_b)
    assert other_get.status_code == 404
    other_resume = client.post(
        f"/api/v1/workflows/coach/{run_id}/resume",
        headers=headers_b,
        json={"approved": True},
    )
    assert other_resume.status_code == 404

    # 4. Approve & customize task -> resumes at plan_next_step and finishes cleanly
    resume_resp = client.post(
        f"/api/v1/workflows/coach/{run_id}/resume",
        headers=headers_a,
        json={
            "approved": True,
            "custom_task_title": "Deep BST Interval Drill",
            "custom_duration_minutes": 35,
        },
    )
    assert resume_resp.status_code == 200
    resumed = resume_resp.json()
    assert resumed["status"] == "completed"
    assert resumed["resume_node"] is None
    assert resumed["steps_executed"] == 4
    assert [step["step_index"] for step in resumed["trace_json"]] == [1, 2, 3, 4]
    assert resumed["state_json"]["node_history"] == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
        "plan_next_step",
    ]
    assert resumed["state_json"]["created_task"]["title"] == "Deep BST Interval Drill"
    assert resumed["state_json"]["created_task"]["duration_minutes"] == 35

    tasks = db_session.query(StudyTask).all()
    assert len(tasks) == 1
    assert tasks[0].title == "Deep BST Interval Drill"
    assert tasks[0].duration_minutes == 35

    # 5. Double-resume guard -> 409 Conflict and no duplicate task
    second_resume = client.post(
        f"/api/v1/workflows/coach/{run_id}/resume",
        headers=headers_a,
        json={"approved": True},
    )
    assert second_resume.status_code == 409
    assert db_session.query(StudyTask).count() == 1


def test_hitl_decline_and_single_shot_modes(db_session: Session, tmp_path) -> None:
    client = _build_client(db_session, tmp_path)
    headers = _register_and_login(client, "decline")

    # HITL Decline (approved=False)
    paused_resp = client.post(
        "/api/v1/workflows/coach/start",
        headers=headers,
        json={"target_skill_id": "recursion_basics", "require_approval": True},
    )
    assert paused_resp.status_code == 201
    run_id = paused_resp.json()["id"]

    declined_resp = client.post(
        f"/api/v1/workflows/coach/{run_id}/resume",
        headers=headers,
        json={"approved": False},
    )
    assert declined_resp.status_code == 200
    declined = declined_resp.json()
    assert declined["status"] == "completed"
    assert declined["steps_executed"] == 4
    assert declined["state_json"]["created_task"] is None
    assert "declined" in declined["state_json"]["final_summary"].lower()
    assert db_session.query(StudyTask).count() == 0

    # Single-shot mode (require_approval=False) completes in 1 call
    single_resp = client.post(
        "/api/v1/workflows/coach/start",
        headers=headers,
        json={"target_skill_id": "dp_memoization", "require_approval": False},
    )
    assert single_resp.status_code == 201
    single = single_resp.json()
    assert single["status"] == "completed"
    assert single["resume_node"] is None
    assert single["steps_executed"] == 4
    assert single["state_json"]["created_task"] is not None
    assert db_session.query(StudyTask).count() == 1
