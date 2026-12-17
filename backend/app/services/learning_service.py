from datetime import datetime, timezone
import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import InvalidSubmissionError, ResourceNotFoundError
from app.dkt.predictor import HeuristicMasteryEstimator, MasteryEstimator
from app.dkt.revision import build_revision_plan
from app.models.learning import Question, Skill, StudentInteraction, UserSkillState
from app.repositories import analytics_repo, learning_repo, planner_repo
from app.schemas.learning import (
    AssessmentSubmitOut,
    AssessmentSubmitRequest,
    CycleStageOut,
    LearningPathOut,
    RevisionPlanOut,
    UserSkillStateOut,
)

CYCLE_STAGE_DEFINITIONS = [
    (1, "Understand Me", "Goal discovery, current comfort levels, and baseline routine."),
    (2, "Discover My Gaps", "Diagnostic assessments and precise misconception detection."),
    (3, "Understand Why", "Distinguish conceptual gaps from application or planning barriers."),
    (4, "Design My Strategy", "Compare worked examples, visual models, or structured challenges."),
    (5, "Practice & Improve", "Adaptive follow-up exercises to demonstrate progress."),
    (6, "Reflect & Adapt", "Update evidence-based mastery and calibrate the next cycle."),
]


def _calculate_updated_mastery(
    current_score: float | None,
    is_correct: bool,
    question_type: str,
) -> tuple[float, str]:
    """Compute updated mastery score and status (isolated for Phase 4 DKT swap-in)."""
    baseline = 50.0 if current_score is None else current_score
    if is_correct:
        delta = 35.0 if question_type == "followup" else 20.0
        new_score = min(100.0, baseline + delta)
        new_status = "mastered" if new_score >= 80.0 else "developing"
    else:
        new_score = max(15.0, baseline - 10.0)
        new_status = "gap_detected"
    return round(new_score, 2), new_status


def list_skills(db: Session) -> list[Skill]:
    return learning_repo.list_skills(db)


def get_questions_for_skill(db: Session, skill_id: str) -> list[Question]:
    if learning_repo.get_skill(db, skill_id) is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")
    return learning_repo.get_questions_by_skill(db, skill_id)


def submit_assessment(
    db: Session,
    user_id: uuid.UUID,
    payload: AssessmentSubmitRequest,
    estimator: MasteryEstimator | None = None,
) -> AssessmentSubmitOut:
    question = learning_repo.get_question(db, payload.question_id)
    if question is None:
        raise ResourceNotFoundError(f"Question '{payload.question_id}' not found.")

    if question.skill_id != payload.skill_id:
        raise InvalidSubmissionError(
            f"Question '{payload.question_id}' does not belong to skill '{payload.skill_id}'."
        )

    selected_opt = next(
        (opt for opt in question.options if opt.get("id") == payload.selected_option_id),
        None,
    )
    if selected_opt is None:
        raise InvalidSubmissionError(
            f"Option '{payload.selected_option_id}' is not valid for question '{payload.question_id}'."
        )

    is_correct = bool(selected_opt.get("is_correct"))
    misconception = selected_opt.get("misconception")
    feedback = str(selected_opt.get("feedback") or "")

    interaction_count = learning_repo.get_interaction_count(db, user_id)
    interaction = StudentInteraction(
        user_id=user_id,
        skill_id=payload.skill_id,
        question_id=question.id,
        selected_answer=payload.selected_option_id,
        is_correct=is_correct,
        diagnosed_misconception=misconception,
        confidence_level=payload.confidence_level,
        time_spent_ms=payload.time_spent_ms,
        attempt_sequence=interaction_count + 1,
    )
    learning_repo.create_interaction(db, interaction)

    existing_state = learning_repo.get_user_skill_state(db, user_id, payload.skill_id)
    current_score = existing_state.mastery_score if existing_state is not None else None
    resolved_estimator = estimator or HeuristicMasteryEstimator()
    updated_score, new_status, mastery_source = resolved_estimator.estimate_skill_update(
        db,
        user_id,
        skill_id=payload.skill_id,
        current_score=current_score,
        is_correct=is_correct,
        question_type=question.question_type,
    )
    now = datetime.now(timezone.utc)

    if existing_state is None:
        state_obj = UserSkillState(
            user_id=user_id,
            skill_id=payload.skill_id,
            mastery_score=updated_score,
            evidence_count=1,
            status=new_status,
            last_assessed_at=now,
        )
    else:
        existing_state.mastery_score = updated_score
        existing_state.evidence_count += 1
        existing_state.status = new_status
        existing_state.last_assessed_at = now
        state_obj = existing_state

    learning_repo.upsert_user_skill_state(db, state_obj)

    if is_correct:
        suggested_stage = 6 if question.question_type == "followup" else 5
    else:
        suggested_stage = 3

    profile = planner_repo.get_profile_by_user(db, user_id)
    if profile is not None:
        profile.current_cycle_stage = suggested_stage

    db.commit()

    return AssessmentSubmitOut(
        is_correct=is_correct,
        selected_option_id=payload.selected_option_id,
        feedback=feedback,
        diagnosed_misconception=misconception,
        concept_tested=question.concept_tested,
        updated_mastery_score=updated_score,
        new_status=new_status,
        suggested_next_stage=suggested_stage,
        mastery_source=mastery_source,
    )


def get_learning_path(db: Session, user_id: uuid.UUID) -> LearningPathOut:
    profile = planner_repo.get_profile_by_user(db, user_id)
    current_stage = profile.current_cycle_stage if profile is not None else 1

    stages = [
        CycleStageOut(
            stage=stage_num,
            name=name,
            description=desc,
            completed=current_stage > stage_num,
            active=current_stage == stage_num,
        )
        for stage_num, name, desc in CYCLE_STAGE_DEFINITIONS
    ]

    skill_rows = analytics_repo.get_skills_with_user_states(db, user_id)
    skill_states: list[UserSkillStateOut] = []
    for skill, state in skill_rows:
        if state is None:
            skill_states.append(
                UserSkillStateOut(
                    skill_id=skill.id,
                    mastery_score=0.0,
                    evidence_count=0,
                    status="unassessed",
                    last_assessed_at=None,
                )
            )
        else:
            skill_states.append(UserSkillStateOut.model_validate(state))

    return LearningPathOut(
        current_cycle_stage=current_stage,
        stages=stages,
        skill_states=skill_states,
    )


def get_revision_recommendations(
    db: Session,
    user_id: uuid.UUID,
    estimator: MasteryEstimator | None = None,
    *,
    now: datetime | None = None,
) -> RevisionPlanOut:
    """Build an Ebbinghaus + DKT spaced-revision plan ranked by urgency."""
    resolved_estimator = estimator or HeuristicMasteryEstimator()
    dkt_prediction = resolved_estimator.predict_all_skills(db, user_id)

    skills = learning_repo.list_skills(db)
    states = {state.skill_id: state for state in learning_repo.list_user_skill_states(db, user_id)}
    skill_rows = [(skill, states.get(skill.id)) for skill in skills]

    profile = planner_repo.get_profile_by_user(db, user_id)
    preferred_format = profile.preferred_format if profile is not None else None
    strategy_aggregates = analytics_repo.get_strategy_aggregates(db, user_id)

    return build_revision_plan(
        skill_rows=skill_rows,
        dkt_prediction=dkt_prediction,
        strategy_aggregates=strategy_aggregates,
        preferred_format=preferred_format,
        now=now,
    )
