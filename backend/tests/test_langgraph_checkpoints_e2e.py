from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
from langgraph.types import Command
import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.api.deps import (
    get_dkt_estimator,
    get_optional_llm_client,
    get_rag_embedder,
    get_vector_manager,
)
from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.dkt.predictor import HeuristicMasteryEstimator
from app.main import create_app
from app.models import (
    LangGraphCheckpoint,
    LangGraphWrite,
    LearnerProfile,
    Question,
    StudyTask,
    User,
)
from app.rag.embeddings import l2_normalize
from app.rag.pipeline import UserVectorIndexManager
from app.workflows import (
    CoachingWorkflowContext,
    SqlAlchemyCheckpointSaver,
    build_langgraph_coaching_app,
)


class _FastDummyEmbedder:
    dimension = 3

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return l2_normalize(np.ones((len(texts), 3), dtype=np.float32))

    def embed_query(self, _text: str) -> np.ndarray:
        return l2_normalize(np.ones(3, dtype=np.float32))


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each LangGraph checkpoint test inside a rolled-back outer transaction."""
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


def _create_user(db: Session, tag: str) -> User:
    user = User(
        email=f"lg_ckpt_{tag}_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name=f"LG Checkpoint {tag}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format="worked_example"))
    db.flush()
    return user


def _build_client(db_session: Session, tmp_path) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_dkt_estimator] = lambda: HeuristicMasteryEstimator()
    app.dependency_overrides[get_optional_llm_client] = lambda: None
    app.dependency_overrides[get_rag_embedder] = lambda: _FastDummyEmbedder()
    app.dependency_overrides[get_vector_manager] = lambda: UserVectorIndexManager(base_dir=tmp_path)
    return TestClient(app)


def _register_and_login(client: TestClient, tag: str) -> dict[str, str]:
    email = f"lg_http_{tag}_{uuid.uuid4().hex[:8]}@example.com"
    pw = "StrongPassword123!"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": pw, "full_name": f"LG HTTP {tag}"},
    )
    assert reg.status_code == 201
    login = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_fresh_graph_restart_with_sqlalchemy_checkpointer(db_session: Session) -> None:
    user = _create_user(db_session, "restart")
    other_user = _create_user(db_session, "other")
    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )

    initial_q_count = (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    )

    thread_id = f"pg-thread-{uuid.uuid4()}"
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 12}

    saver_1 = SqlAlchemyCheckpointSaver(db_session, user.id)
    graph_1 = build_langgraph_coaching_app(ctx, checkpointer=saver_1)
    paused = graph_1.invoke(
        {"target_skill_id": "bst_invariants", "require_approval": True, "node_history": []},
        config=config,
        durability="sync",
    )
    assert "__interrupt__" in paused
    assert (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
        == initial_q_count + 1
    )
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0

    assert (
        db_session.query(LangGraphCheckpoint)
        .filter(
            LangGraphCheckpoint.user_id == user.id,
            LangGraphCheckpoint.thread_id == thread_id,
        )
        .count()
        >= 1
    )
    assert (
        db_session.query(LangGraphWrite)
        .filter(
            LangGraphWrite.user_id == user.id,
            LangGraphWrite.thread_id == thread_id,
        )
        .count()
        >= 1
    )

    # list() returns user-scoped checkpoints, invisible to another user
    assert len(list(saver_1.list(config))) >= 1
    other_saver = SqlAlchemyCheckpointSaver(db_session, other_user.id)
    assert list(other_saver.list(config)) == []

    # Simulate process restart: brand-new saver + freshly compiled graph
    saver_2 = SqlAlchemyCheckpointSaver(db_session, user.id)
    graph_2 = build_langgraph_coaching_app(ctx, checkpointer=saver_2)

    snapshot = graph_2.get_state(config)
    assert snapshot.next == ("approval_gate",)
    assert snapshot.tasks and snapshot.tasks[0].interrupts
    assert snapshot.tasks[0].interrupts[0].value["skill_id"] == "bst_invariants"

    completed = graph_2.invoke(
        Command(
            resume={
                "approved": True,
                "custom_task_title": "Restarted BST Task",
                "custom_duration_minutes": 40,
            }
        ),
        config=config,
        durability="sync",
    )
    assert "__interrupt__" not in completed
    assert completed["node_history"] == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
        "approval_gate",
        "plan_next_step",
    ]
    assert (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
        == initial_q_count + 1
    )
    tasks = db_session.query(StudyTask).filter(StudyTask.user_id == user.id).all()
    assert len(tasks) == 1
    assert tasks[0].title == "Restarted BST Task"
    assert tasks[0].duration_minutes == 40


def test_langgraph_http_e2e_hitl_isolation_and_guards(
    db_session: Session, tmp_path
) -> None:
    client = _build_client(db_session, tmp_path)

    unauth = client.post("/api/v1/workflows/langgraph/start", json={})
    assert unauth.status_code in (401, 403)

    headers_a = _register_and_login(client, "alpha")
    headers_b = _register_and_login(client, "beta")

    # 1. Start paused run
    start_resp = client.post(
        "/api/v1/workflows/langgraph/start",
        headers=headers_a,
        json={"target_skill_id": "bst_invariants", "require_approval": True},
    )
    assert start_resp.status_code == 201
    started = start_resp.json()
    thread_id = started["thread_id"]
    assert started["status"] == "paused"
    assert started["next_nodes"] == ["approval_gate"]
    assert started["interrupt_payload"]["skill_id"] == "bst_invariants"
    assert db_session.query(StudyTask).count() == 0

    # 2. GET persisted checkpoint state
    get_resp = client.get(f"/api/v1/workflows/langgraph/{thread_id}", headers=headers_a)
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] == "paused"
    assert get_resp.json()["interrupt_payload"]["skill_id"] == "bst_invariants"

    # 3. Cross-user 404 isolation
    assert (
        client.get(f"/api/v1/workflows/langgraph/{thread_id}", headers=headers_b).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/workflows/langgraph/{thread_id}/resume",
            headers=headers_b,
            json={"approved": True},
        ).status_code
        == 404
    )

    # 4. Resume with custom task
    resumed_resp = client.post(
        f"/api/v1/workflows/langgraph/{thread_id}/resume",
        headers=headers_a,
        json={
            "approved": True,
            "custom_task_title": "HTTP LangGraph BST",
            "custom_duration_minutes": 45,
        },
    )
    assert resumed_resp.status_code == 200
    resumed = resumed_resp.json()
    assert resumed["status"] == "completed"
    assert resumed["next_nodes"] == []
    assert resumed["interrupt_payload"] is None
    assert resumed["state"]["created_task"]["title"] == "HTTP LangGraph BST"
    assert resumed["state"]["created_task"]["duration_minutes"] == 45

    tasks = db_session.query(StudyTask).all()
    assert len(tasks) == 1
    assert tasks[0].duration_minutes == 45

    # 5. Double-resume guard -> 409 Conflict
    double_resume = client.post(
        f"/api/v1/workflows/langgraph/{thread_id}/resume",
        headers=headers_a,
        json={"approved": True},
    )
    assert double_resume.status_code == 409
    assert db_session.query(StudyTask).count() == 1

    # 6. Decline path -> 0 additional StudyTasks created
    decline_start = client.post(
        "/api/v1/workflows/langgraph/start",
        headers=headers_a,
        json={"target_skill_id": "recursion_basics", "require_approval": True},
    )
    assert decline_start.status_code == 201
    decline_tid = decline_start.json()["thread_id"]

    declined_resp = client.post(
        f"/api/v1/workflows/langgraph/{decline_tid}/resume",
        headers=headers_a,
        json={"approved": False},
    )
    assert declined_resp.status_code == 200
    declined = declined_resp.json()
    assert declined["status"] == "completed"
    assert declined["state"]["created_task"] is None
    assert "declined" in declined["state"]["final_summary"].lower()
    assert db_session.query(StudyTask).count() == 1
