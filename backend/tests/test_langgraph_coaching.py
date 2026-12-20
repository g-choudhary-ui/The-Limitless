from collections.abc import Generator
from datetime import datetime, timezone
from typing import TypedDict
import uuid

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import START, StateGraph
from langgraph.types import Command
import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import engine
from app.dkt.predictor import HeuristicMasteryEstimator
from app.models import (
    LearnerProfile,
    Question,
    StudentInteraction,
    StudyTask,
    User,
    UserSkillState,
)
from app.rag import pipeline as rag_pipeline
from app.rag.embeddings import l2_normalize
from app.rag.pipeline import UserVectorIndexManager
from app.repositories import learning_repo
from app.workflows import CoachingWorkflowContext, build_langgraph_coaching_app


class _DummyEmbedder:
    dimension = 3

    def _encode(self, text: str) -> np.ndarray:
        lowered = text.lower()
        return np.array(
            [
                1.0 if ("bst" in lowered or "ancestor" in lowered or "interval" in lowered) else 0.1,
                1.0 if ("recursion" in lowered or "base case" in lowered) else 0.1,
                1.0 if ("cache" in lowered or "memo" in lowered) else 0.1,
            ],
            dtype=np.float32,
        )

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return l2_normalize(np.vstack([self._encode(t) for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return l2_normalize(self._encode(text))


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each LangGraph test inside a rolled-back outer PostgreSQL transaction."""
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
        email=f"lg_{label}_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name=f"LangGraph {label}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format="visual_diagram"))
    db.flush()
    return user


def test_langgraph_hitl_interrupt_and_command_resume_no_replay(
    db_session: Session, tmp_path
) -> None:
    user = _create_user(db_session, "hitl")
    now = datetime.now(timezone.utc)

    db_session.add(
        UserSkillState(
            user_id=user.id,
            skill_id="bst_invariants",
            mastery_score=30.0,
            evidence_count=2,
            status="gap_detected",
            last_assessed_at=now,
        )
    )
    db_session.add(
        StudentInteraction(
            user_id=user.id,
            skill_id="bst_invariants",
            question_id="q_bst_1",
            selected_answer="B",
            is_correct=False,
            diagnosed_misconception="local_parent_only_comparison",
            confidence_level="low",
            time_spent_ms=3900,
            attempt_sequence=1,
        )
    )
    db_session.flush()

    embedder = _DummyEmbedder()
    vector_manager = UserVectorIndexManager(base_dir=tmp_path)
    rag_pipeline.ingest_material(
        db_session,
        user.id,
        filename="bst_notes.md",
        content_type="text/markdown",
        raw_bytes_or_text=(
            "# BST Invariants\n\n"
            "Every node in a binary search tree must satisfy the propagated ancestor "
            "min/max interval invariant."
        ),
        embedder=embedder,
        vector_manager=vector_manager,
        skill_id="bst_invariants",
    )

    initial_q_count = (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    )

    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
        rag_embedder=embedder,
        vector_manager=vector_manager,
        llm_client=None,
    )
    graph = build_langgraph_coaching_app(ctx, checkpointer=InMemorySaver())
    config = {
        "configurable": {"thread_id": f"thread-{uuid.uuid4()}"},
        "recursion_limit": 12,
    }

    # Phase A: Invoke until interrupt() inside approval_gate
    paused = graph.invoke(
        {"require_approval": True, "node_history": []},
        config=config,
    )
    assert "__interrupt__" in paused
    assert graph.get_state(config).next == ("approval_gate",)
    assert paused["diagnosed_skill_id"] == "bst_invariants"
    assert len(paused["rag_citations"]) >= 1
    assert paused["node_history"] == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
    ]
    assert (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
        == initial_q_count + 1
    )
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0

    # Phase B: Resume with approval + custom fields -> must NOT replay generate_intervention!
    completed = graph.invoke(
        Command(
            resume={
                "approved": True,
                "custom_task_title": "LangGraph BST Drill",
                "custom_duration_minutes": 30,
            }
        ),
        config=config,
    )
    assert "__interrupt__" not in completed
    assert graph.get_state(config).next == ()
    assert completed["node_history"] == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
        "approval_gate",
        "plan_next_step",
    ]
    assert completed["created_task"]["title"] == "LangGraph BST Drill"
    assert completed["created_task"]["duration_minutes"] == 30

    # Still exactly +1 Question (generate_intervention was checkpointed, not re-executed)
    assert (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
        == initial_q_count + 1
    )

    tasks = db_session.query(StudyTask).filter(StudyTask.user_id == user.id).all()
    assert len(tasks) == 1
    assert tasks[0].title == "LangGraph BST Drill"
    assert tasks[0].duration_minutes == 30


def test_langgraph_hitl_decline_creates_zero_tasks(db_session: Session) -> None:
    user = _create_user(db_session, "decline")
    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )
    graph = build_langgraph_coaching_app(ctx, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": f"decline-{uuid.uuid4()}"}, "recursion_limit": 12}

    paused = graph.invoke(
        {"target_skill_id": "recursion_basics", "require_approval": True, "node_history": []},
        config=config,
    )
    assert "__interrupt__" in paused

    resumed = graph.invoke(Command(resume={"approved": False}), config=config)
    assert resumed["approval_granted"] is False
    assert resumed["created_task"] is None
    assert "declined" in resumed["final_summary"].lower()
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0


def test_langgraph_all_mastered_early_exit(db_session: Session) -> None:
    user = _create_user(db_session, "mastered")
    now = datetime.now(timezone.utc)
    for skill in learning_repo.list_skills(db_session):
        db_session.add(
            UserSkillState(
                user_id=user.id,
                skill_id=skill.id,
                mastery_score=95.0,
                evidence_count=3,
                status="mastered",
                last_assessed_at=now,
            )
        )
    db_session.flush()

    initial_q_count = (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    )

    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )
    graph = build_langgraph_coaching_app(ctx, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": f"mastered-{uuid.uuid4()}"}}

    result = graph.invoke({"node_history": []}, config=config)
    assert result["all_mastered"] is True
    assert result["node_history"] == ["diagnose_profile", "summarize_mastery"]
    assert result.get("created_task") is None
    assert (
        db_session.query(Question).filter(Question.question_type == "ai_generated").count()
        == initial_q_count
    )
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0


def test_langgraph_recursion_limit_raises_error_on_cycle() -> None:
    class _CycleState(TypedDict):
        count: int

    cycle_builder: StateGraph[_CycleState] = StateGraph(_CycleState)
    cycle_builder.add_node("step_a", lambda s: {"count": s["count"] + 1})
    cycle_builder.add_node("step_b", lambda s: {"count": s["count"] + 1})
    cycle_builder.add_edge(START, "step_a")
    cycle_builder.add_edge("step_a", "step_b")
    cycle_builder.add_edge("step_b", "step_a")

    cyclic_app = cycle_builder.compile()
    with pytest.raises(GraphRecursionError):
        cyclic_app.invoke({"count": 0}, config={"recursion_limit": 4})
