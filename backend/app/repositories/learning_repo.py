import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.learning import Question, Skill, StudentInteraction, UserSkillState


def list_skills(db: Session) -> list[Skill]:
    stmt = select(Skill).order_by(Skill.subject.asc(), Skill.title.asc())
    return list(db.scalars(stmt).all())


def get_skill(db: Session, skill_id: str) -> Skill | None:
    return db.get(Skill, skill_id)


def get_questions_by_skill(db: Session, skill_id: str) -> list[Question]:
    stmt = (
        select(Question)
        .where(Question.skill_id == skill_id)
        .order_by(Question.created_at.asc(), Question.id.asc())
    )
    return list(db.scalars(stmt).all())


def get_question(db: Session, question_id: str) -> Question | None:
    return db.get(Question, question_id)


def create_question(db: Session, question_obj: Question) -> Question:
    db.add(question_obj)
    db.flush()
    return question_obj


def get_user_skill_state(
    db: Session,
    user_id: uuid.UUID,
    skill_id: str,
) -> UserSkillState | None:
    stmt = select(UserSkillState).where(
        UserSkillState.user_id == user_id,
        UserSkillState.skill_id == skill_id,
    )
    return db.scalars(stmt).first()


def list_user_skill_states(db: Session, user_id: uuid.UUID) -> list[UserSkillState]:
    stmt = (
        select(UserSkillState)
        .where(UserSkillState.user_id == user_id)
        .order_by(UserSkillState.skill_id.asc())
    )
    return list(db.scalars(stmt).all())


def upsert_user_skill_state(db: Session, state_obj: UserSkillState) -> UserSkillState:
    db.add(state_obj)
    db.flush()
    return state_obj


def get_interaction_count(db: Session, user_id: uuid.UUID) -> int:
    stmt = select(func.count(StudentInteraction.id)).where(
        StudentInteraction.user_id == user_id
    )
    return int(db.scalar(stmt) or 0)


def create_interaction(
    db: Session,
    interaction_obj: StudentInteraction,
) -> StudentInteraction:
    db.add(interaction_obj)
    db.flush()
    return interaction_obj


def get_latest_misconception(
    db: Session,
    user_id: uuid.UUID,
    skill_id: str,
) -> str | None:
    stmt = (
        select(StudentInteraction.diagnosed_misconception)
        .where(
            StudentInteraction.user_id == user_id,
            StudentInteraction.skill_id == skill_id,
            StudentInteraction.diagnosed_misconception.is_not(None),
        )
        .order_by(
            StudentInteraction.created_at.desc(),
            StudentInteraction.attempt_sequence.desc(),
        )
        .limit(1)
    )
    return db.scalar(stmt)


def list_user_interactions(
    db: Session,
    user_id: uuid.UUID,
) -> list[StudentInteraction]:
    stmt = (
        select(StudentInteraction)
        .where(StudentInteraction.user_id == user_id)
        .order_by(
            StudentInteraction.created_at.asc(),
            StudentInteraction.attempt_sequence.asc(),
        )
    )
    return list(db.scalars(stmt).all())
