import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import InvalidSubmissionError, ResourceNotFoundError
from app.llm.base import StructuredGenerationResult, StructuredLLMClient
from app.llm.prompts import (
    build_adaptive_question_prompt,
    build_expression_eval_prompt,
    build_misconception_explainer_prompt,
)
from app.repositories import learning_repo, planner_repo
from app.schemas.ai import (
    AdaptiveExplanationAIOut,
    ExpressionEvalAIOut,
    GeneratedQuestionAIOut,
)


def evaluate_expression(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient,
    *,
    student_explanation: str,
    skill_id: str | None = None,
    concept: str | None = None,
    style: str = "interview",
) -> StructuredGenerationResult[ExpressionEvalAIOut]:
    """Evaluate a student's explanation using LearnerProfile & Skill context."""
    cleaned_explanation = student_explanation.strip()
    if not cleaned_explanation:
        raise InvalidSubmissionError("Student explanation cannot be empty.")

    if skill_id is not None:
        skill = learning_repo.get_skill(db, skill_id)
        if skill is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")
        concept_title = skill.title
        concept_description = skill.description
    elif concept is not None and concept.strip():
        concept_title = concept.strip()
        concept_description = "Core computer science concept explanation."
    else:
        raise InvalidSubmissionError("Either 'skill_id' or 'concept' must be provided.")

    profile = planner_repo.get_profile_by_user(db, user_id)
    spec = build_expression_eval_prompt(
        concept_title=concept_title,
        concept_description=concept_description,
        student_explanation=cleaned_explanation,
        style=style,
        current_study=profile.current_study if profile else None,
        difficulty_type=profile.difficulty_type if profile else None,
    )

    return llm_client.generate_structured(
        prompt=spec.prompt,
        response_model=ExpressionEvalAIOut,
        system_instruction=spec.system_instruction,
        temperature=0.15,
        max_output_tokens=1024,
    )


def explain_misconception(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient,
    *,
    skill_id: str,
    misconception: str | None = None,
) -> StructuredGenerationResult[AdaptiveExplanationAIOut]:
    """Generate a personalized explanation tailored to preferred_format and mastery."""
    skill = learning_repo.get_skill(db, skill_id)
    if skill is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")

    profile = planner_repo.get_profile_by_user(db, user_id)
    state = learning_repo.get_user_skill_state(db, user_id, skill_id)

    preferred_format = (
        profile.preferred_format
        if profile is not None and profile.preferred_format
        else "worked_example"
    )
    resolved_misconception = (
        misconception.strip()
        if misconception is not None and misconception.strip()
        else learning_repo.get_latest_misconception(db, user_id, skill_id)
    ) or "core_conceptual_gap"

    spec = build_misconception_explainer_prompt(
        skill_title=skill.title,
        skill_description=skill.description,
        misconception=resolved_misconception,
        preferred_format=preferred_format,
        mastery_score=state.mastery_score if state else 0.0,
        skill_status=state.status if state else "unassessed",
        current_study=profile.current_study if profile else None,
    )

    return llm_client.generate_structured(
        prompt=spec.prompt,
        response_model=AdaptiveExplanationAIOut,
        system_instruction=spec.system_instruction,
        temperature=0.4,
        max_output_tokens=1200,
    )


def generate_adaptive_question(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient,
    *,
    skill_id: str,
    target_misconception: str | None = None,
    difficulty: str = "medium",
) -> StructuredGenerationResult[GeneratedQuestionAIOut]:
    """Generate an adaptive 4-option diagnostic MCQ targeting a student's gaps."""
    skill = learning_repo.get_skill(db, skill_id)
    if skill is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")

    state = learning_repo.get_user_skill_state(db, user_id, skill_id)
    resolved_misconception = (
        target_misconception.strip()
        if target_misconception is not None and target_misconception.strip()
        else learning_repo.get_latest_misconception(db, user_id, skill_id)
    )

    spec = build_adaptive_question_prompt(
        skill_title=skill.title,
        skill_description=skill.description,
        difficulty=difficulty,
        mastery_score=state.mastery_score if state else 0.0,
        target_misconception=resolved_misconception,
    )

    return llm_client.generate_structured(
        prompt=spec.prompt,
        response_model=GeneratedQuestionAIOut,
        system_instruction=spec.system_instruction,
        temperature=0.55,
        max_output_tokens=1400,
    )
