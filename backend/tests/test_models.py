from datetime import datetime, timedelta, timezone
from collections.abc import Generator
import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seed import seed_curriculum
from app.db.session import engine
from app.models import (
    LearnerProfile,
    Question,
    Skill,
    StudentInteraction,
    StudyTask,
    User,
    UserSkillState,
)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Run each model test inside a rolled-back outer transaction using savepoints."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def _create_test_user(db: Session, suffix: str | None = None) -> User:
    tag = suffix or uuid.uuid4().hex[:8]
    user = User(
        email=f"student_{tag}@limitless.test",
        hashed_password="hashed_placeholder_password",
        full_name="Test Student",
    )
    db.add(user)
    db.flush()
    return user


def _create_test_skill(db: Session, skill_id: str | None = None) -> Skill:
    sid = skill_id or f"skill_{uuid.uuid4().hex[:8]}"
    skill = Skill(
        id=sid,
        subject="Computer Science",
        title="Test Skill",
        description="Skill used for model constraint tests.",
        difficulty="Beginner",
        estimated_minutes=10,
        prerequisites=[],
    )
    db.add(skill)
    db.flush()
    return skill


def test_user_and_profile_cascade_delete(db_session: Session) -> None:
    """Deleting a User cascades in PostgreSQL and removes their LearnerProfile."""
    user = _create_test_user(db_session)
    profile = LearnerProfile(
        user_id=user.id,
        current_study="Computer Science",
        goals=["Master algorithms"],
        current_cycle_stage=2,
    )
    db_session.add(profile)
    db_session.commit()

    profile_id = profile.id
    db_session.delete(user)
    db_session.commit()

    assert db_session.get(LearnerProfile, profile_id) is None


def test_duplicate_user_skill_state_raises_integrity_error(db_session: Session) -> None:
    """Composite UniqueConstraint prevents duplicate (user_id, skill_id) mastery rows."""
    user = _create_test_user(db_session)
    skill = _create_test_skill(db_session)

    db_session.add(UserSkillState(user_id=user.id, skill_id=skill.id, mastery_score=40.0))
    db_session.commit()

    db_session.add(UserSkillState(user_id=user.id, skill_id=skill.id, mastery_score=65.0))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize(
    "factory",
    [
        lambda user, skill: UserSkillState(user_id=user.id, skill_id=skill.id, mastery_score=150.0),
        lambda user, _skill: LearnerProfile(user_id=user.id, current_cycle_stage=9),
        lambda user, _skill: StudyTask(user_id=user.id, title="Invalid", duration_minutes=0),
    ],
)
def test_check_constraints_enforced(db_session: Session, factory) -> None:
    """Database CheckConstraints reject out-of-range scores, stages, and task durations."""
    user = _create_test_user(db_session)
    skill = _create_test_skill(db_session)

    db_session.add(factory(user, skill))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_student_interactions_chronological_order(db_session: Session) -> None:
    """StudentInteraction logs chronological sequences per user for Phase 4 DKT."""
    user = _create_test_user(db_session)
    skill = _create_test_skill(db_session)
    base_time = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    # Insert out of order intentionally to prove ORDER BY retrieves true sequence.
    attempts = [
        (3, True, base_time + timedelta(minutes=10)),
        (1, False, base_time),
        (2, False, base_time + timedelta(minutes=5)),
    ]
    for seq, correct, ts in attempts:
        db_session.add(
            StudentInteraction(
                user_id=user.id,
                skill_id=skill.id,
                selected_answer="A" if correct else "B",
                is_correct=correct,
                attempt_sequence=seq,
                time_spent_ms=12000 * seq,
                created_at=ts,
            )
        )
    db_session.commit()

    ordered = (
        db_session.query(StudentInteraction)
        .filter(StudentInteraction.user_id == user.id)
        .order_by(StudentInteraction.created_at.asc(), StudentInteraction.attempt_sequence.asc())
        .all()
    )

    assert [row.attempt_sequence for row in ordered] == [1, 2, 3]
    assert [row.is_correct for row in ordered] == [False, False, True]


def test_seed_curriculum_idempotent(db_session: Session) -> None:
    """Running seed_curriculum twice populates skills and questions without duplicates."""
    first = seed_curriculum(db_session)
    second = seed_curriculum(db_session)

    assert first == {"skills_seeded": 4, "questions_seeded": 2}
    assert second == {"skills_seeded": 4, "questions_seeded": 2}
    assert db_session.query(Skill).count() == 4
    assert db_session.query(Question).count() == 2
