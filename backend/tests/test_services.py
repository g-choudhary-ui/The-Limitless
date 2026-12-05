from collections.abc import Generator
from pathlib import Path
import uuid

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import InvalidSubmissionError, ResourceNotFoundError
from app.db.seed import seed_curriculum
from app.db.session import engine
from app.models import LearnerProfile, StudentInteraction, User
from app.schemas import (
    AssessmentSubmitRequest,
    OnboardingRequest,
    ReflectionCreate,
    StrategyExperimentCreate,
    TaskBarrierRequest,
    TaskCreate,
    TaskUpdate,
)
from app.services import analytics_service, learning_service, planner_service


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Run each service test inside a rolled-back outer transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def _create_user_with_profile(db: Session, tag: str = "student") -> User:
    user = User(
        email=f"{tag}.{uuid.uuid4().hex[:8]}@limitless.test",
        hashed_password="hashed_password",
        full_name=f"Student {tag}",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, current_cycle_stage=2))
    db.commit()
    return user


def test_repositories_and_services_have_zero_fastapi_imports() -> None:
    """Layer separation guard: repositories and services never import FastAPI or HTTPException."""
    app_dir = Path(__file__).resolve().parent.parent / "app"
    for folder in ("repositories", "services"):
        for py_file in (app_dir / folder).glob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            assert "fastapi" not in source.lower(), f"Forbidden fastapi import in {py_file.name}"
            assert "HTTPException" not in source, f"Forbidden HTTPException in {py_file.name}"


def test_submit_assessment_wrong_then_followup_correct_flow(db_session: Session) -> None:
    """Wrong diagnostic -> stage 3 + gap_detected; follow-up correct -> seq 2 + stage 6."""
    seed_curriculum(db_session)
    user = _create_user_with_profile(db_session, "bst")

    wrong_out = learning_service.submit_assessment(
        db_session,
        user.id,
        AssessmentSubmitRequest(
            skill_id="bst_invariants",
            question_id="q_bst_1",
            selected_option_id="B",
            confidence_level="high",
            time_spent_ms=14500,
        ),
    )

    assert wrong_out.is_correct is False
    assert wrong_out.diagnosed_misconception == "base_case_confusion"
    assert wrong_out.updated_mastery_score == 40.0
    assert wrong_out.new_status == "gap_detected"
    assert wrong_out.suggested_next_stage == 3

    profile = planner_service.get_profile(db_session, user.id)
    assert profile.current_cycle_stage == 3

    followup_out = learning_service.submit_assessment(
        db_session,
        user.id,
        AssessmentSubmitRequest(
            skill_id="bst_invariants",
            question_id="q_bst_followup",
            selected_option_id="A",
            confidence_level="medium",
            time_spent_ms=9200,
        ),
    )

    assert followup_out.is_correct is True
    assert followup_out.updated_mastery_score == 75.0
    assert followup_out.new_status == "developing"
    assert followup_out.suggested_next_stage == 6

    interactions = (
        db_session.query(StudentInteraction)
        .filter(StudentInteraction.user_id == user.id)
        .order_by(StudentInteraction.attempt_sequence.asc())
        .all()
    )
    assert [i.attempt_sequence for i in interactions] == [1, 2]
    assert [i.time_spent_ms for i in interactions] == [14500, 9200]

    path = learning_service.get_learning_path(db_session, user.id)
    assert path.current_cycle_stage == 6
    assert path.stages[5].active is True
    assert len(path.skill_states) == 4


def test_submit_assessment_validation_errors(db_session: Session) -> None:
    """Missing question, mismatched skill_id, and invalid option raise domain errors."""
    seed_curriculum(db_session)
    user = _create_user_with_profile(db_session, "err")

    with pytest.raises(ResourceNotFoundError):
        learning_service.submit_assessment(
            db_session,
            user.id,
            AssessmentSubmitRequest(
                skill_id="bst_invariants",
                question_id="nonexistent_q",
                selected_option_id="A",
            ),
        )

    with pytest.raises(InvalidSubmissionError):
        learning_service.submit_assessment(
            db_session,
            user.id,
            AssessmentSubmitRequest(
                skill_id="recursion_basics",
                question_id="q_bst_1",
                selected_option_id="A",
            ),
        )

    with pytest.raises(InvalidSubmissionError):
        learning_service.submit_assessment(
            db_session,
            user.id,
            AssessmentSubmitRequest(
                skill_id="bst_invariants",
                question_id="q_bst_1",
                selected_option_id="Z",
            ),
        )


def test_analytics_zero_data_edge_case(db_session: Session) -> None:
    """Brand-new student with zero activity gets clean zeros and unassessed radar skills."""
    seed_curriculum(db_session)
    user = _create_user_with_profile(db_session, "fresh")

    overview = analytics_service.get_overview(db_session, user.id)
    assert overview.total_interactions == 0
    assert overview.overall_accuracy == 0.0
    assert overview.avg_mastery == 0.0
    assert overview.skills_mastered == 0
    assert overview.skills_developing == 0
    assert overview.active_gaps == 0
    assert overview.unassessed_skills == 4
    assert overview.strategy_efficacy == []

    radar = analytics_service.get_skills_radar(db_session, user.id)
    assert len(radar.skills) == 4
    assert all(s.assessed is False for s in radar.skills)
    assert all(s.demonstrated == 0.0 for s in radar.skills)
    assert all(s.evidence_status == "Unassessed" for s in radar.skills)


def test_analytics_computes_real_metrics_from_activity(db_session: Session) -> None:
    """Overview and radar reflect actual interactions and strategy experiments."""
    seed_curriculum(db_session)
    user = _create_user_with_profile(db_session, "metrics")

    learning_service.submit_assessment(
        db_session,
        user.id,
        AssessmentSubmitRequest(
            skill_id="bst_invariants",
            question_id="q_bst_1",
            selected_option_id="A",
        ),
    )
    learning_service.submit_assessment(
        db_session,
        user.id,
        AssessmentSubmitRequest(
            skill_id="bst_invariants",
            question_id="q_bst_followup",
            selected_option_id="A",
        ),
    )
    planner_service.record_strategy_experiment(
        db_session,
        user.id,
        StrategyExperimentCreate(
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=88.0,
            clarity_rating=5,
            followup_correct=True,
        ),
    )

    overview = analytics_service.get_overview(db_session, user.id)
    assert overview.total_interactions == 2
    assert overview.overall_accuracy == 100.0
    assert overview.skills_mastered == 1
    assert overview.unassessed_skills == 3
    assert overview.avg_mastery == 100.0
    assert len(overview.strategy_efficacy) == 1
    assert overview.strategy_efficacy[0].recommended is True

    radar = analytics_service.get_skills_radar(db_session, user.id)
    by_id = {s.skill_id: s for s in radar.skills}
    assert by_id["bst_invariants"].assessed is True
    assert by_id["bst_invariants"].evidence_status == "Mastered"
    assert by_id["dp_memoization"].assessed is False
    assert by_id["dp_memoization"].evidence_status == "Unassessed"


def test_planner_cross_user_isolation_and_barrier_reschedule(db_session: Session) -> None:
    """User B cannot modify User A's tasks; barriers reschedule cleanly with guidance."""
    seed_curriculum(db_session)
    user_a = _create_user_with_profile(db_session, "plan_a")
    user_b = _create_user_with_profile(db_session, "plan_b")

    updated_profile = planner_service.update_onboarding(
        db_session,
        user_a.id,
        OnboardingRequest(
            current_study="B.Tech CS",
            goals=["  Ace SWE Internships  ", ""],
            daily_study_hours=2.5,
        ),
    )
    assert updated_profile.goals == ["Ace SWE Internships"]
    assert updated_profile.current_cycle_stage >= 2

    task = planner_service.create_task(
        db_session,
        user_a.id,
        TaskCreate(
            title="Review BST range intervals",
            duration_minutes=20,
            skill_id="bst_invariants",
        ),
    )

    with pytest.raises(ResourceNotFoundError):
        planner_service.update_task(
            db_session,
            user_b.id,
            task.id,
            TaskUpdate(status="completed"),
        )

    with pytest.raises(ResourceNotFoundError):
        planner_service.record_barrier(
            db_session,
            user_b.id,
            task.id,
            TaskBarrierRequest(barrier_reason="task_too_large"),
        )

    rescheduled = planner_service.record_barrier(
        db_session,
        user_a.id,
        task.id,
        TaskBarrierRequest(barrier_reason="task_too_large"),
    )
    assert rescheduled.status == "rescheduled"
    assert rescheduled.barrier_reason == "task_too_large"
    assert rescheduled.adjustment_suggested is not None

    reflection = planner_service.create_reflection(
        db_session,
        user_a.id,
        ReflectionCreate(
            what_understood="Ancestors restrict subtree bounds.",
            what_helped="Worked counter-example with 25.",
            best_approach="worked_example",
            next_step="Solve 2 recursion checks.",
        ),
    )
    assert len(planner_service.list_reflections(db_session, user_a.id)) == 1
    assert len(planner_service.list_reflections(db_session, user_b.id)) == 0
    assert reflection.user_id == user_a.id
