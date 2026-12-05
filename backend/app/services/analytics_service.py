import uuid

from sqlalchemy.orm import Session

from app.repositories import analytics_repo
from app.schemas.analytics import (
    AnalyticsOverviewOut,
    RadarSkillOut,
    SkillsRadarOut,
    StrategyEfficacyOut,
)

DEFAULT_TARGET_PROFILE = "Software Engineering Intern (Algorithms & Systems)"
DEFAULT_REQUIRED_MASTERY = 80.0

STATUS_LABELS = {
    "unassessed": "Unassessed",
    "gap_detected": "Gap Detected",
    "developing": "Developing",
    "mastered": "Mastered",
}


def get_skills_radar(db: Session, user_id: uuid.UUID) -> SkillsRadarOut:
    rows = analytics_repo.get_skills_with_user_states(db, user_id)
    radar_skills: list[RadarSkillOut] = []

    for skill, state in rows:
        assessed = state is not None and state.evidence_count > 0
        if assessed and state is not None:
            demonstrated = round(float(state.mastery_score), 2)
            status_key = state.status
        else:
            demonstrated = 0.0
            status_key = "unassessed"

        radar_skills.append(
            RadarSkillOut(
                skill_id=skill.id,
                subject=skill.subject,
                title=skill.title,
                demonstrated=demonstrated,
                required=DEFAULT_REQUIRED_MASTERY,
                assessed=assessed,
                evidence_status=STATUS_LABELS.get(status_key, status_key.replace("_", " ").title()),
            )
        )

    return SkillsRadarOut(target_profile=DEFAULT_TARGET_PROFILE, skills=radar_skills)


def get_overview(db: Session, user_id: uuid.UUID) -> AnalyticsOverviewOut:
    interaction_stats = analytics_repo.get_interaction_stats(db, user_id)
    total_interactions = interaction_stats["total_interactions"]
    correct_count = interaction_stats["correct_count"]
    overall_accuracy = (
        round((correct_count / total_interactions) * 100.0, 2)
        if total_interactions > 0
        else 0.0
    )

    skill_rows = analytics_repo.get_skills_with_user_states(db, user_id)
    skills_mastered = 0
    skills_developing = 0
    active_gaps = 0
    unassessed_skills = 0
    assessed_scores: list[float] = []

    for _skill, state in skill_rows:
        if state is None or state.evidence_count == 0 or state.status == "unassessed":
            unassessed_skills += 1
            continue

        assessed_scores.append(float(state.mastery_score))
        if state.status == "mastered":
            skills_mastered += 1
        elif state.status == "gap_detected":
            active_gaps += 1
        else:
            skills_developing += 1

    avg_mastery = (
        round(sum(assessed_scores) / len(assessed_scores), 2)
        if assessed_scores
        else 0.0
    )

    raw_strategies = analytics_repo.get_strategy_aggregates(db, user_id)
    max_retention = max((row["avg_retention"] for row in raw_strategies), default=0.0)
    strategy_efficacy = [
        StrategyEfficacyOut(
            strategy_type=row["strategy_type"],
            avg_retention=row["avg_retention"],
            trials_completed=row["trials_completed"],
            success_rate=row["success_rate"],
            recommended=(
                row["trials_completed"] > 0
                and (row["avg_retention"] >= 75.0 or row["avg_retention"] == max_retention)
            ),
        )
        for row in raw_strategies
    ]

    return AnalyticsOverviewOut(
        total_interactions=total_interactions,
        overall_accuracy=overall_accuracy,
        avg_mastery=avg_mastery,
        skills_mastered=skills_mastered,
        skills_developing=skills_developing,
        active_gaps=active_gaps,
        unassessed_skills=unassessed_skills,
        strategy_efficacy=strategy_efficacy,
    )
