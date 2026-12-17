from collections.abc import Generator
import json
import uuid

import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import engine
from app.dkt.predictor import HeuristicMasteryEstimator
from app.models import LearnerProfile, StudyTask, User
from app.rag import pipeline as rag_pipeline
from app.rag.embeddings import l2_normalize
from app.rag.pipeline import UserVectorIndexManager
from app.tools import (
    ToolExecutionContext,
    build_default_tool_registry,
)


class DeterministicKeywordEmbedder:
    """Fast offline 4D embedder mapping CS topics cleanly without model weights."""

    dimension = 4

    def _encode_one(self, text: str) -> np.ndarray:
        lowered = text.lower()
        vec = np.array(
            [
                1.0 if ("bst" in lowered or "binary search tree" in lowered) else 0.1,
                1.0 if ("recursion" in lowered or "base case" in lowered) else 0.1,
                1.0 if ("cache" in lowered or "invalidation" in lowered) else 0.1,
                1.0 if ("dynamic programming" in lowered or "memo" in lowered) else 0.1,
            ],
            dtype=np.float32,
        )
        return vec

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        matrix = np.vstack([self._encode_one(t) for t in texts])
        return l2_normalize(matrix)

    def embed_query(self, text: str) -> np.ndarray:
        return l2_normalize(self._encode_one(text))


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each tool registry test inside a rolled-back PostgreSQL transaction."""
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
        email=f"tool_{label}_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name=f"Tool User {label}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format="worked_example"))
    db.flush()
    return user


def test_tool_schemas_have_zero_secret_or_tenant_fields() -> None:
    registry = build_default_tool_registry()
    tools = registry.list_tools()

    assert {t.name for t in tools} == {
        "get_learning_path",
        "get_revision_plan",
        "get_skills_radar",
        "search_study_materials",
        "create_study_task",
        "list_study_tasks",
    }

    for tool in tools:
        schema = tool.json_schema()
        serialized = json.dumps(schema).lower()
        assert "user_id" not in serialized, f"Leaked user_id in {tool.name}"
        assert '"db"' not in serialized, f"Leaked db in {tool.name}"
        assert "dkt_estimator" not in serialized
        assert "llm_client" not in serialized

    with pytest.raises(ValueError, match="already registered"):
        registry.register(tools[0])


def test_dispatch_valid_end_to_end_tools(db_session: Session, tmp_path) -> None:
    registry = build_default_tool_registry()
    user = _create_user(db_session, "e2e")
    embedder = DeterministicKeywordEmbedder()
    vector_manager = UserVectorIndexManager(base_dir=tmp_path)

    rag_pipeline.ingest_material(
        db_session,
        user.id,
        filename="bst_notes.md",
        content_type="text/markdown",
        raw_bytes_or_text=(
            "# BST Invariants\n\n"
            "Every node in a binary search tree must satisfy the full ancestor min/max "
            "interval constraint, not only an immediate parent check."
        ),
        embedder=embedder,
        vector_manager=vector_manager,
        skill_id="bst_invariants",
    )

    ctx = ToolExecutionContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
        rag_embedder=embedder,
        vector_manager=vector_manager,
        llm_client=None,
    )

    create_res = registry.dispatch(
        ctx,
        "create_study_task",
        {
            "title": "Practice BST ancestor intervals",
            "duration_minutes": 25,
            "skill_id": "bst_invariants",
            "goal_label": "Algorithms",
        },
    )
    assert create_res.success is True
    assert isinstance(create_res.data, dict)
    assert create_res.data["title"] == "Practice BST ancestor intervals"
    assert create_res.data["duration_minutes"] == 25
    assert create_res.data["skill_id"] == "bst_invariants"
    assert json.dumps(create_res.to_llm_payload())

    created_in_db = db_session.query(StudyTask).filter(StudyTask.user_id == user.id).all()
    assert len(created_in_db) == 1

    list_res = registry.dispatch(ctx, "list_study_tasks", {"status_filter": "pending"})
    assert list_res.success is True
    assert isinstance(list_res.data, list)
    assert len(list_res.data) == 1
    assert list_res.data[0]["title"] == "Practice BST ancestor intervals"

    path_res = registry.dispatch(ctx, "get_learning_path", None)
    assert path_res.success is True
    assert isinstance(path_res.data, dict)
    assert path_res.data["current_cycle_stage"] == 1
    assert len(path_res.data["stages"]) == 6

    rev_res = registry.dispatch(ctx, "get_revision_plan", {"limit": 2})
    assert rev_res.success is True
    assert isinstance(rev_res.data, dict)
    assert rev_res.data["mastery_source"] == "heuristic"
    assert len(rev_res.data["recommendations"]) == 2

    radar_res = registry.dispatch(ctx, "get_skills_radar", {})
    assert radar_res.success is True
    assert isinstance(radar_res.data, dict)
    assert len(radar_res.data["skills"]) >= 4

    rag_res = registry.dispatch(
        ctx,
        "search_study_materials",
        {"question": "What BST invariant must every node satisfy?", "top_k": 2},
    )
    assert rag_res.success is True
    assert isinstance(rag_res.data, dict)
    assert rag_res.data["found_in_context"] is True
    assert len(rag_res.data["citations"]) >= 1


def test_dispatch_graceful_failure_recovery(db_session: Session) -> None:
    registry = build_default_tool_registry()
    user = _create_user(db_session, "errors")
    ctx = ToolExecutionContext(db=db_session, user_id=user.id)

    unknown_res = registry.dispatch(ctx, "drop_db", {})
    assert unknown_res.success is False
    assert unknown_res.error is not None and "Unknown tool" in unknown_res.error

    invalid_args_res = registry.dispatch(
        ctx,
        "create_study_task",
        {"title": "Bad Duration Task", "duration_minutes": -5},
    )
    assert invalid_args_res.success is False
    assert invalid_args_res.error is not None and "Invalid arguments" in invalid_args_res.error

    # Extra tenant field injected by prompt injection must also be rejected cleanly.
    injected_res = registry.dispatch(
        ctx,
        "get_learning_path",
        {"user_id": str(uuid.uuid4())},
    )
    assert injected_res.success is False
    assert injected_res.error is not None and "Invalid arguments" in injected_res.error

    missing_skill_res = registry.dispatch(
        ctx,
        "create_study_task",
        {
            "title": "Study unknown skill",
            "duration_minutes": 20,
            "skill_id": "nonexistent_skill",
        },
    )
    assert missing_skill_res.success is False
    assert missing_skill_res.error is not None and "not found" in missing_skill_res.error.lower()

    rag_unavailable_res = registry.dispatch(
        ctx,
        "search_study_materials",
        {"question": "Explain binary search tree invariants"},
    )
    assert rag_unavailable_res.success is True
    assert isinstance(rag_unavailable_res.data, dict)
    assert rag_unavailable_res.data["found_in_context"] is False


def test_multi_user_tool_isolation(db_session: Session) -> None:
    registry = build_default_tool_registry()
    student_a = _create_user(db_session, "student_a")
    student_b = _create_user(db_session, "student_b")

    ctx_a = ToolExecutionContext(db=db_session, user_id=student_a.id)
    ctx_b = ToolExecutionContext(db=db_session, user_id=student_b.id)

    create_res = registry.dispatch(
        ctx_a,
        "create_study_task",
        {"title": "Private task for Student A", "duration_minutes": 30},
    )
    assert create_res.success is True

    list_a = registry.dispatch(ctx_a, "list_study_tasks", {})
    list_b = registry.dispatch(ctx_b, "list_study_tasks", {})

    assert list_a.success is True and isinstance(list_a.data, list)
    assert len(list_a.data) == 1
    assert list_b.success is True
    assert list_b.data == []
