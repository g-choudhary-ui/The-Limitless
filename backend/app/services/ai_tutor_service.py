import logging
import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import (
    InvalidSubmissionError,
    LLMServiceError,
    ResourceNotFoundError,
)
from app.llm.base import StructuredGenerationResult, StructuredLLMClient
from app.llm.prompts import (
    build_adaptive_question_prompt,
    build_expression_eval_prompt,
    build_misconception_explainer_prompt,
)
from app.models.learning import Question
from app.repositories import learning_repo, planner_repo
from app.schemas.ai import (
    AIMetadataOut,
    AdaptiveExplanationAIOut,
    AdaptiveExplanationAPIOut,
    ExpressionEvalAIOut,
    ExpressionEvalAPIOut,
    GeneratedQuestionAIOut,
    GeneratedQuestionAPIOut,
    GeneratedQuestionOption,
)
from app.schemas.learning import QuestionOut

logger = logging.getLogger(__name__)


def _fallback_meta() -> AIMetadataOut:
    return AIMetadataOut(
        mode="deterministic_fallback",
        model="deterministic-fallback",
        latency_ms=0,
        total_tokens=None,
    )


def _fallback_expression_eval(
    concept_title: str,
    student_explanation: str,
) -> ExpressionEvalAIOut:
    lower = student_explanation.lower()
    has_mechanism = any(
        kw in lower
        for kw in (
            "ancestor",
            "bound",
            "range",
            "base case",
            "terminate",
            "cache",
            "memo",
            "left",
            "right",
            "root",
        )
    )
    has_polish = len(student_explanation.split()) >= 12

    if has_mechanism and has_polish:
        return ExpressionEvalAIOut(
            conceptual_score=85,
            clarity_score=82,
            structure_score=80,
            diagnosis="sound_understanding",
            diagnosis_explanation=(
                f"Your explanation of {concept_title} captures the core invariant clearly."
            ),
            strengths=[
                "Identifies key mechanism rather than surface syntax.",
                "Clear, structured reasoning.",
            ],
            missing_key_points=["Add a quick concrete edge-case example to make it interview-ready."],
            refined_version=(
                f"{concept_title} works by enforcing its core invariant consistently across every state transition."
            ),
            recommended_exercise=f"Walk through one boundary example of {concept_title} in 60 seconds.",
        )
    if has_mechanism:
        return ExpressionEvalAIOut(
            conceptual_score=78,
            clarity_score=58,
            structure_score=55,
            diagnosis="expression_difficulty",
            diagnosis_explanation=(
                f"You understand key pieces of {concept_title}, though phrasing can be sharper."
            ),
            strengths=["Correct intuition about the underlying behavior."],
            missing_key_points=["State the exact rule in one crisp opening sentence."],
            refined_version=(
                f"Start with the core rule of {concept_title}, then back it up with one short trace."
            ),
            recommended_exercise="Explain the core rule aloud in under two sentences without filler words.",
        )
    return ExpressionEvalAIOut(
        conceptual_score=45,
        clarity_score=55,
        structure_score=50,
        diagnosis="conceptual_gap",
        diagnosis_explanation=(
            f"Your attempt is a start, but the core mechanism of {concept_title} needs clearer grounding."
        ),
        strengths=["Attempted to reason through the concept independently."],
        missing_key_points=[
            f"Identify the main invariant or stopping condition in {concept_title}."
        ],
        refined_version=(
            f"{concept_title} relies on explicit boundary rules that prevent invalid states."
        ),
        recommended_exercise=f"Review a visual counter-example for {concept_title} and re-explain it.",
    )


def _fallback_misconception_explanation(
    skill_title: str,
    misconception: str,
    preferred_format: str,
) -> AdaptiveExplanationAIOut:
    valid_format = (
        preferred_format
        if preferred_format
        in ("worked_example", "visual_diagram", "active_practice", "structured_text")
        else "worked_example"
    )
    walkthroughs = {
        "visual_diagram": (
            f"Map {skill_title} as boxes with strict entry/exit boundaries: "
            f"[Input State] -> [Invariant Check] -> [Next Step]. Notice where '{misconception}' breaks the box boundary."
        ),
        "active_practice": (
            f"Mini-drill for {skill_title}: trace the smallest invalid input first and predict where '{misconception}' fails before writing code."
        ),
        "structured_text": (
            f"1. State the global rule for {skill_title}. 2. Verify preconditions before recursing or updating state. "
            f"3. Avoid '{misconception}' by checking boundary cases explicitly."
        ),
        "worked_example": (
            f"Step-by-step trace for {skill_title}: start with a 3-step example, test the boundary condition directly, "
            f"and confirm why '{misconception}' produces the wrong result."
        ),
    }
    return AdaptiveExplanationAIOut(
        title=f"Clearing Up {skill_title}",
        format_used=valid_format,  # type: ignore[arg-type]
        core_intuition=f"Resolving '{misconception}' starts with checking global invariants, not just local steps.",
        tailored_walkthrough=walkthroughs[valid_format],
        common_trap_warning=f"Watch out for '{misconception}' when edge-case inputs hit boundary conditions.",
        quick_check_question=f"What boundary condition must hold true on the very first step of {skill_title}?",
    )


def _fallback_adaptive_question(
    skill_id: str,
    skill_title: str,
    difficulty: str,
) -> GeneratedQuestionAIOut:
    presets: dict[str, dict[str, object]] = {
        "recursion_basics": {
            "prompt": (
                "Consider `def countdown(n): if n == 1: return 1; return countdown(n - 1)`. "
                "What happens when you call `countdown(0)`?"
            ),
            "concept_tested": "Base case reachability and termination",
            "options": [
                GeneratedQuestionOption(
                    id="A",
                    text="It hits infinite recursion until RecursionError because n skips past 1.",
                    is_correct=True,
                    misconception=None,
                    feedback="Correct! Decrementing 0 produces -1, -2, ... and never reaches n == 1.",
                ),
                GeneratedQuestionOption(
                    id="B",
                    text="It returns 0 immediately because 0 is falsy in Python.",
                    is_correct=False,
                    misconception="implicit_truthiness_base_case",
                    feedback="Python only stops when your explicit `if` condition matches; `n == 1` is False for 0.",
                ),
                GeneratedQuestionOption(
                    id="C",
                    text="It returns 1 because the base case catches all numbers <= 1.",
                    is_correct=False,
                    misconception="equality_vs_inequality_bound",
                    feedback="Look closely: the check is `n == 1`, not `n <= 1`.",
                ),
                GeneratedQuestionOption(
                    id="D",
                    text="It raises a SyntaxError before running.",
                    is_correct=False,
                    misconception="runtime_vs_syntax_error",
                    feedback="The syntax is valid Python; the bug occurs at runtime during recursion.",
                ),
            ],
        },
        "dp_memoization": {
            "prompt": (
                "Why does adding a memo dictionary reduce naive recursive Fibonacci from exponential to linear time?"
            ),
            "concept_tested": "Caching overlapping subproblems",
            "options": [
                GeneratedQuestionOption(
                    id="A",
                    text="Each unique subproblem f(k) is computed once and reused in O(1) lookup.",
                    is_correct=True,
                    misconception=None,
                    feedback="Exactly! Memoization avoids recomputing the same subproblem tree repeatedly.",
                ),
                GeneratedQuestionOption(
                    id="B",
                    text="Dictionaries execute Python loops in parallel across CPU cores.",
                    is_correct=False,
                    misconception="hash_map_parallelism_myth",
                    feedback="Dict lookup is O(1) sequential hashing, not parallel execution.",
                ),
                GeneratedQuestionOption(
                    id="C",
                    text="Memoization removes the need for any base case.",
                    is_correct=False,
                    misconception="base_case_omission",
                    feedback="Base cases are still required so recursion terminates on smallest inputs.",
                ),
                GeneratedQuestionOption(
                    id="D",
                    text="It sorts subproblems automatically so only n/2 states exist.",
                    is_correct=False,
                    misconception="state_space_miscount",
                    feedback="All n+1 states are still visited once; sorting is not involved.",
                ),
            ],
        },
        "cache_invalidation": {
            "prompt": (
                "In a cache-aside pattern, what risk arises if a write updates the database but forgets to invalidate or update the cache?"
            ),
            "concept_tested": "Cache-database consistency",
            "options": [
                GeneratedQuestionOption(
                    id="A",
                    text="Subsequent reads hit the cache and receive stale outdated data.",
                    is_correct=True,
                    misconception=None,
                    feedback="Right! Cache hits bypass the database, serving stale data until TTL expires.",
                ),
                GeneratedQuestionOption(
                    id="B",
                    text="The database automatically rolls back the write transaction.",
                    is_correct=False,
                    misconception="coupled_cache_db_transaction",
                    feedback="Relational databases have no built-in awareness of an external cache.",
                ),
                GeneratedQuestionOption(
                    id="C",
                    text="The cache deletes all unrelated keys immediately.",
                    is_correct=False,
                    misconception="global_eviction_confusion",
                    feedback="Forgetting invalidation leaves old entries intact rather than wiping the cache.",
                ),
                GeneratedQuestionOption(
                    id="D",
                    text="Cache hit latency increases from O(1) to O(n).",
                    is_correct=False,
                    misconception="correctness_vs_complexity",
                    feedback="The issue is data staleness (correctness), not lookup speed.",
                ),
            ],
        },
    }

    preset = presets.get(skill_id)
    if preset is not None:
        return GeneratedQuestionAIOut(
            prompt=str(preset["prompt"]),
            concept_tested=str(preset["concept_tested"]),
            difficulty=difficulty,
            options=list(preset["options"]),  # type: ignore[arg-type]
        )

    return GeneratedQuestionAIOut(
        prompt=(
            f"When solving a boundary edge case in {skill_title}, which check prevents silent invariant bugs?"
        ),
        concept_tested=f"Core invariant of {skill_title}",
        difficulty=difficulty,
        options=[
            GeneratedQuestionOption(
                id="A",
                text="Verify the global invariant across propagated bounds and base cases.",
                is_correct=True,
                misconception=None,
                feedback="Correct! Propagated bounds catch deep structural violations early.",
            ),
            GeneratedQuestionOption(
                id="B",
                text="Check only the immediate neighbor without tracking prior constraints.",
                is_correct=False,
                misconception="local_invariant_bias",
                feedback="Local checks miss violations introduced by ancestor/global constraints.",
            ),
            GeneratedQuestionOption(
                id="C",
                text="Skip empty or zero-sized edge cases to simplify the function.",
                is_correct=False,
                misconception="base_case_confusion",
                feedback="Skipping base cases causes runtime crashes or infinite loops.",
            ),
            GeneratedQuestionOption(
                id="D",
                text="Assume valid input structure without running boundary assertions.",
                is_correct=False,
                misconception="unchecked_assumptions",
                feedback="Validating edge cases explicitly is essential for reliable code.",
            ),
        ],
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


def evaluate_expression_with_fallback(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient | None,
    *,
    student_explanation: str,
    skill_id: str | None = None,
    concept: str | None = None,
    style: str = "interview",
    allow_fallback: bool = True,
) -> ExpressionEvalAPIOut:
    """Evaluate explanation with live Gemini or honest deterministic fallback."""
    cleaned_explanation = student_explanation.strip()
    if not cleaned_explanation:
        raise InvalidSubmissionError("Student explanation cannot be empty.")

    if skill_id is not None:
        skill = learning_repo.get_skill(db, skill_id)
        if skill is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")
        concept_title = skill.title
    elif concept is not None and concept.strip():
        concept_title = concept.strip()
    else:
        raise InvalidSubmissionError("Either 'skill_id' or 'concept' must be provided.")

    if llm_client is not None:
        try:
            res = evaluate_expression(
                db,
                user_id,
                llm_client,
                student_explanation=cleaned_explanation,
                skill_id=skill_id,
                concept=concept,
                style=style,
            )
            return ExpressionEvalAPIOut(
                evaluation=res.data,
                meta=AIMetadataOut(
                    mode="live_gemini",
                    model=res.model,
                    latency_ms=res.latency_ms,
                    total_tokens=res.total_tokens,
                ),
            )
        except LLMServiceError as exc:
            if not allow_fallback:
                raise
            logger.warning("evaluate_expression falling back due to LLM error: %s", exc)

    elif not allow_fallback:
        raise LLMServiceError("LLM client is not configured and fallback is disabled.")

    return ExpressionEvalAPIOut(
        evaluation=_fallback_expression_eval(concept_title, cleaned_explanation),
        meta=_fallback_meta(),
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


def explain_misconception_with_fallback(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient | None,
    *,
    skill_id: str,
    misconception: str | None = None,
    allow_fallback: bool = True,
) -> AdaptiveExplanationAPIOut:
    """Explain a misconception with live Gemini or honest deterministic fallback."""
    skill = learning_repo.get_skill(db, skill_id)
    if skill is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")

    if llm_client is not None:
        try:
            res = explain_misconception(
                db,
                user_id,
                llm_client,
                skill_id=skill_id,
                misconception=misconception,
            )
            return AdaptiveExplanationAPIOut(
                explanation=res.data,
                meta=AIMetadataOut(
                    mode="live_gemini",
                    model=res.model,
                    latency_ms=res.latency_ms,
                    total_tokens=res.total_tokens,
                ),
            )
        except LLMServiceError as exc:
            if not allow_fallback:
                raise
            logger.warning("explain_misconception falling back due to LLM error: %s", exc)

    elif not allow_fallback:
        raise LLMServiceError("LLM client is not configured and fallback is disabled.")

    profile = planner_repo.get_profile_by_user(db, user_id)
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

    return AdaptiveExplanationAPIOut(
        explanation=_fallback_misconception_explanation(
            skill.title,
            resolved_misconception,
            preferred_format,
        ),
        meta=_fallback_meta(),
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


def generate_and_save_adaptive_question(
    db: Session,
    user_id: uuid.UUID,
    llm_client: StructuredLLMClient | None,
    *,
    skill_id: str,
    target_misconception: str | None = None,
    difficulty: str = "medium",
    allow_fallback: bool = True,
) -> GeneratedQuestionAPIOut:
    """Generate an adaptive MCQ, persist it to PostgreSQL, and return public QuestionOut."""
    skill = learning_repo.get_skill(db, skill_id)
    if skill is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")

    generated: GeneratedQuestionAIOut | None = None
    meta: AIMetadataOut | None = None

    if llm_client is not None:
        try:
            res = generate_adaptive_question(
                db,
                user_id,
                llm_client,
                skill_id=skill_id,
                target_misconception=target_misconception,
                difficulty=difficulty,
            )
            generated = res.data
            meta = AIMetadataOut(
                mode="live_gemini",
                model=res.model,
                latency_ms=res.latency_ms,
                total_tokens=res.total_tokens,
            )
        except LLMServiceError as exc:
            if not allow_fallback:
                raise
            logger.warning("generate_adaptive_question falling back due to LLM error: %s", exc)

    elif not allow_fallback:
        raise LLMServiceError("LLM client is not configured and fallback is disabled.")

    if generated is None or meta is None:
        generated = _fallback_adaptive_question(skill_id, skill.title, difficulty)
        meta = _fallback_meta()

    question_orm = Question(
        id=f"ai_{uuid.uuid4().hex[:12]}",
        skill_id=skill_id,
        prompt=generated.prompt,
        options=[opt.model_dump() for opt in generated.options],
        concept_tested=generated.concept_tested,
        difficulty=generated.difficulty,
        question_type="ai_generated",
    )
    learning_repo.create_question(db, question_orm)
    db.commit()
    db.refresh(question_orm)

    return GeneratedQuestionAPIOut(
        question=QuestionOut.model_validate(question_orm),
        meta=meta,
    )
