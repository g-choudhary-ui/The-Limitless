from collections.abc import Generator
import uuid

import pytest
from sqlalchemy.orm import Session

from app.db.seed import seed_curriculum
from app.db.session import engine
from app.models import (
    Skill,
    StrategyExperiment,
    StudentInteraction,
    StudyTask,
    User,
    UserSkillState,
)
from app.repositories import analytics_repo, learning_repo, planner_repo


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Run each repository test inside a rolled-back outer transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def _create_user(db: Session, tag: str) -> User:
    user = User(
        email=f"{tag}.{uuid.uuid4().hex[:8]}@limitless.test",
        hashed_password="hashed_password",
        full_name=f"User {tag}",
    )
    db.add(user)
    db.flush()
    return user


def test_interaction_count_scoped_per_user(db_session: Session) -> None:
    """Interaction counts for attempt_sequence never leak across users."""
    seed_curriculum(db_session)
    user_a = _create_user(db_session, "alpha")
    user_b = _create_user(db_session, "beta")

    for seq in (1, 2):
        learning_repo.create_interaction(
            db_session,
            StudentInteraction(
                user_id=user_a.id,
                skill_id="bst_invariants",
                question_id="q_bst_1",
                selected_answer="A",
                is_correct=True,
                attempt_sequence=seq,
            ),
        )
    learning_repo.create_interaction(
        db_session,
        StudentInteraction(
            user_id=user_b.id,
            skill_id="bst_invariants",
            question_id="q_bst_1",
            selected_answer="B",
            is_correct=False,
            attempt_sequence=1,
        ),
    )
    db_session.commit()

    assert learning_repo.get_interaction_count(db_session, user_a.id) == 2
    assert learning_repo.get_interaction_count(db_session, user_b.id) == 1


def test_get_task_for_user_isolates_ownership(db_session: Session) -> None:
    """get_task_for_user returns None when User B queries User A's task ID."""
    user_a = _create_user(db_session, "owner")
    user_b = _create_user(db_session, "other")

    task = planner_repo.create_task(
        db_session,
        StudyTask(
            user_id=user_a.id,
            title="Practice BST bounds",
            duration_minutes=20,
        ),
    )
    db_session.commit()

    assert planner_repo.get_task_for_user(db_session, user_a.id, task.id) is not None
    assert planner_repo.get_task_for_user(db_session, user_b.id, task.id) is None


def test_analytics_repo_group_by_and_left_outer_join(db_session: Session) -> None:
    """LEFT OUTER JOIN keeps unassessed skills and GROUP BY computes exact strategy metrics."""
    seed_curriculum(db_session)
    user_a = _create_user(db_session, "ana_a")
    user_b = _create_user(db_session, "ana_b")

    # User A assesses only 1 of 4 seeded skills; User B assesses another skill.
    learning_repo.upsert_user_skill_state(
        db_session,
        UserSkillState(
            user_id=user_a.id,
            skill_id="bst_invariants",
            mastery_score=75.0,
            evidence_count=2,
            status="developing",
        ),
    )
    learning_repo.upsert_user_skill_state(
        db_session,
        UserSkillState(
            user_id=user_b.id,
            skill_id="recursion_basics",
            mastery_score=90.0,
            evidence_count=3,
            status="mastered",
        ),
    )

    # User A strategy trials: worked_example (80, 90; 1/2 followup_correct), visual_diagram (70; 1/1)
    # User B strategy trial should not pollute User A's aggregation.
    experiments = [
        StrategyExperiment(
            user_id=user_a.id,
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=80.0,
            clarity_rating=4,
            followup_correct=True,
        ),
        StrategyExperiment(
            user_id=user_a.id,
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=90.0,
            clarity_rating=5,
            followup_correct=False,
        ),
        StrategyExperiment(
            user_id=user_a.id,
            skill_id="recursion_basics",
            strategy_type="visual_diagram",
            retention_score=70.0,
            clarity_rating=4,
            followup_correct=True,
        ),
        StrategyExperiment(
            user_id=user_b.id,
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=10.0,
            clarity_rating=1,
            followup_correct=False,
        ),
    ]
    for exp in experiments:
        planner_repo.create_strategy_experiment(db_session, exp)
    db_session.commit()

    total_skills = db_session.query(Skill).count()
    skill_pairs = analytics_repo.get_skills_with_user_states(db_session, user_a.id)
    assert len(skill_pairs) == total_skills

    by_skill = {skill.id: state for skill, state in skill_pairs}
    assert by_skill["bst_invariants"] is not None
    assert by_skill["bst_invariants"].mastery_score == 75.0
    assert by_skill["recursion_basics"] is None
    assert by_skill["dp_memoization"] is None

    aggregates = analytics_repo.get_strategy_aggregates(db_session, user_a.id)
    assert [row["strategy_type"] for row in aggregates] == ["worked_example", "visual_diagram"]
    assert aggregates[0] == {
        "strategy_type": "worked_example",
        "trials_completed": 2,
        "avg_retention": 85.0,
        "success_rate": 50.0,
    }
    assert aggregates[1] == {
        "strategy_type": "visual_diagram",
        "trials_completed": 1,
        "avg_retention": 70.0,
        "success_rate": 100.0,
    }
