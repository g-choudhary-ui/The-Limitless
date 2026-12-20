from collections.abc import Generator
from datetime import datetime, timezone
import uuid

import numpy as np
from pydantic import BaseModel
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
from app.workflows import (
    END,
    PAUSE,
    CoachingWorkflowContext,
    CoachingWorkflowState,
    WorkflowGraph,
    build_coaching_workflow,
)


class _CounterState(BaseModel):
    count: int = 0
    branch: str = "fast"
    visited: list[str] = []


class DeterministicRagEmbedder:
    """Fast 3D offline embedder for RAG workflow integration tests."""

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
    """Isolate each workflow test inside a rolled-back outer PostgreSQL transaction."""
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
        email=f"wf_{label}_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name=f"Workflow {label}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format="visual_diagram"))
    db.flush()
    return user


def test_workflow_graph_validation_errors() -> None:
    g: WorkflowGraph[_CounterState, None] = WorkflowGraph()

    with pytest.raises(ValueError, match="reserved"):
        g.add_node(END, lambda s, _c: s)
    with pytest.raises(ValueError, match="reserved"):
        g.add_node(PAUSE, lambda s, _c: s)

    g.add_node("first", lambda s, _c: s)
    with pytest.raises(ValueError, match="already registered"):
        g.add_node("first", lambda s, _c: s)

    with pytest.raises(ValueError, match="entry point"):
        g.validate()

    g.set_entry_point("first")
    g.add_edge("first", "missing_target")
    with pytest.raises(ValueError, match="missing_target"):
        g.validate()

    g2: WorkflowGraph[_CounterState, None] = WorkflowGraph()
    g2.add_node("a", lambda s, _c: s).add_node("b", lambda s, _c: s).set_entry_point("a")
    g2.add_edge("a", "b")
    with pytest.raises(ValueError, match="already has a static"):
        g2.add_conditional_edges("a", lambda _s: "b")


def test_workflow_graph_conditional_cycle_guard_and_pause_resume() -> None:
    # 1. Conditional routing + cycle hitting max_steps
    cyclic: WorkflowGraph[_CounterState, None] = WorkflowGraph()
    cyclic.add_node(
        "inc",
        lambda s, _c: s.model_copy(
            update={"count": s.count + 1, "visited": [*s.visited, "inc"]}
        ),
    )
    cyclic.add_node(
        "bounce",
        lambda s, _c: s.model_copy(update={"visited": [*s.visited, "bounce"]}),
    )
    cyclic.set_entry_point("inc")
    cyclic.add_conditional_edges("inc", lambda s: "bounce" if s.branch == "fast" else END)
    cyclic.add_edge("bounce", "inc")

    cycle_res = cyclic.run(_CounterState(), None, max_steps=4)
    assert cycle_res.status == "max_steps_reached"
    assert cycle_res.steps_executed == 4
    assert cycle_res.state.visited == ["inc", "bounce", "inc", "bounce"]

    # 2. PAUSE -> resume from start_node
    pausable: WorkflowGraph[_CounterState, None] = WorkflowGraph()
    pausable.add_node(
        "step_one",
        lambda s, _c: s.model_copy(update={"count": s.count + 1, "visited": [*s.visited, "step_one"]}),
    )
    pausable.add_node(
        "step_two",
        lambda s, _c: s.model_copy(update={"count": s.count + 10, "visited": [*s.visited, "step_two"]}),
    )
    pausable.set_entry_point("step_one")
    pausable.add_edge("step_one", PAUSE)
    pausable.add_edge("step_two", END)

    paused = pausable.run(_CounterState(), None)
    assert paused.status == "paused"
    assert paused.current_node == PAUSE
    assert paused.steps_executed == 1
    assert paused.state.count == 1

    resumed = pausable.run(paused.state, None, start_node="step_two")
    assert resumed.status == "completed"
    assert resumed.current_node == END
    assert resumed.state.count == 11
    assert resumed.state.visited == ["step_one", "step_two"]


def test_coaching_workflow_gap_branch_e2e(db_session: Session, tmp_path) -> None:
    user = _create_user(db_session, "gap")
    now = datetime.now(timezone.utc)

    db_session.add(
        UserSkillState(
            user_id=user.id,
            skill_id="bst_invariants",
            mastery_score=35.0,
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
            time_spent_ms=4200,
            attempt_sequence=1,
        )
    )
    db_session.flush()

    embedder = DeterministicRagEmbedder()
    vector_manager = UserVectorIndexManager(base_dir=tmp_path)
    rag_pipeline.ingest_material(
        db_session,
        user.id,
        filename="bst_guide.md",
        content_type="text/markdown",
        raw_bytes_or_text=(
            "# BST Ancestor Bounds\n\n"
            "Every node in a binary search tree must satisfy the propagated ancestor "
            "min/max interval bounds, not merely an immediate parent check."
        ),
        embedder=embedder,
        vector_manager=vector_manager,
        skill_id="bst_invariants",
    )

    graph = build_coaching_workflow()
    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
        rag_embedder=embedder,
        vector_manager=vector_manager,
        llm_client=None,
    )

    initial_q_count = db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    result = graph.run(CoachingWorkflowState(), ctx)

    assert result.status == "completed"
    assert result.steps_executed == 4
    assert result.state.all_mastered is False
    assert result.state.diagnosed_skill_id == "bst_invariants"
    assert result.state.misconception_summary == "local_parent_only_comparison"
    assert result.state.node_history == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
        "plan_next_step",
    ]
    assert len(result.state.rag_citations) >= 1
    assert result.state.explanation_payload is not None
    assert result.state.practice_question is not None
    assert result.state.created_task is not None

    after_q_count = db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    assert after_q_count == initial_q_count + 1

    saved_tasks = db_session.query(StudyTask).filter(StudyTask.user_id == user.id).all()
    assert len(saved_tasks) == 1
    assert saved_tasks[0].skill_id == "bst_invariants"


def test_coaching_workflow_early_exit_when_all_mastered(db_session: Session) -> None:
    user = _create_user(db_session, "mastered")
    now = datetime.now(timezone.utc)

    for skill in learning_repo.list_skills(db_session):
        db_session.add(
            UserSkillState(
                user_id=user.id,
                skill_id=skill.id,
                mastery_score=92.0,
                evidence_count=3,
                status="mastered",
                last_assessed_at=now,
            )
        )
    db_session.flush()

    initial_ai_q = db_session.query(Question).filter(Question.question_type == "ai_generated").count()
    graph = build_coaching_workflow()
    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )

    result = graph.run(CoachingWorkflowState(), ctx)
    assert result.status == "completed"
    assert result.steps_executed == 2
    assert result.state.all_mastered is True
    assert result.state.node_history == ["diagnose_profile", "summarize_mastery"]
    assert result.state.practice_question is None
    assert result.state.created_task is None
    assert "exceed" in result.state.final_summary.lower()

    assert db_session.query(Question).filter(Question.question_type == "ai_generated").count() == initial_ai_q
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0


def test_coaching_workflow_explicit_target_and_no_auto_schedule(db_session: Session) -> None:
    user = _create_user(db_session, "nosched")
    graph = build_coaching_workflow()
    ctx = CoachingWorkflowContext(
        db=db_session,
        user_id=user.id,
        dkt_estimator=HeuristicMasteryEstimator(),
    )

    result = graph.run(
        CoachingWorkflowState(
            target_skill_id="recursion_basics",
            auto_schedule=False,
        ),
        ctx,
    )

    assert result.status == "completed"
    assert result.steps_executed == 4
    assert result.state.diagnosed_skill_id == "recursion_basics"
    assert result.state.node_history == [
        "diagnose_profile",
        "investigate_misconception",
        "generate_intervention",
        "plan_next_step",
    ]
    assert result.state.practice_question is not None
    assert result.state.created_task is None
    assert db_session.query(StudyTask).filter(StudyTask.user_id == user.id).count() == 0
