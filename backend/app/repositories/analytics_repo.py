from typing import Any
import uuid

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.learning import Skill, StudentInteraction, UserSkillState
from app.models.planning import StrategyExperiment


def get_interaction_stats(db: Session, user_id: uuid.UUID) -> dict[str, int]:
    stmt = select(
        func.count(StudentInteraction.id).label("total_interactions"),
        func.sum(
            case((StudentInteraction.is_correct.is_(True), 1), else_=0)
        ).label("correct_count"),
    ).where(StudentInteraction.user_id == user_id)

    row = db.execute(stmt).one()
    return {
        "total_interactions": int(row.total_interactions or 0),
        "correct_count": int(row.correct_count or 0),
    }


def get_skills_with_user_states(
    db: Session,
    user_id: uuid.UUID,
) -> list[tuple[Skill, UserSkillState | None]]:
    stmt = (
        select(Skill, UserSkillState)
        .outerjoin(
            UserSkillState,
            (UserSkillState.skill_id == Skill.id) & (UserSkillState.user_id == user_id),
        )
        .order_by(Skill.id.asc())
    )
    return [(skill, state) for skill, state in db.execute(stmt).all()]


def get_strategy_aggregates(db: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    stmt = (
        select(
            StrategyExperiment.strategy_type.label("strategy_type"),
            func.count(StrategyExperiment.id).label("trials_completed"),
            func.avg(StrategyExperiment.retention_score).label("avg_retention"),
            func.sum(
                case((StrategyExperiment.followup_correct.is_(True), 1), else_=0)
            ).label("correct_followups"),
        )
        .where(StrategyExperiment.user_id == user_id)
        .group_by(StrategyExperiment.strategy_type)
        .order_by(func.avg(StrategyExperiment.retention_score).desc())
    )

    aggregates: list[dict[str, Any]] = []
    for row in db.execute(stmt).all():
        trials = int(row.trials_completed or 0)
        avg_retention = float(row.avg_retention or 0.0)
        correct_followups = int(row.correct_followups or 0)
        success_rate = (correct_followups / trials) * 100.0 if trials > 0 else 0.0
        aggregates.append(
            {
                "strategy_type": row.strategy_type,
                "trials_completed": trials,
                "avg_retention": round(avg_retention, 2),
                "success_rate": round(success_rate, 2),
            }
        )
    return aggregates
