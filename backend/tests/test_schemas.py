from datetime import datetime, timezone
import uuid

import pytest
from pydantic import ValidationError

from app.models import (
    LearnerProfile,
    Question,
    Reflection,
    Skill,
    StrategyExperiment,
    StudyTask,
    UserSkillState,
)
from app.schemas import (
    AssessmentSubmitRequest,
    OnboardingRequest,
    ProfileOut,
    QuestionOut,
    ReflectionCreate,
    ReflectionOut,
    SkillOut,
    StrategyExperimentCreate,
    StrategyExperimentOut,
    TaskCreate,
    TaskOut,
    TaskUpdate,
    UserSkillStateOut,
)


def test_question_out_strips_answer_keys_from_orm() -> None:
    """QuestionOut removes secret grading keys from options when serializing ORM rows."""
    question_orm = Question(
        id="q_bst_1",
        skill_id="bst_invariants",
        prompt="Why does local parent-child check fail?",
        options=[
            {
                "id": "A",
                "text": "It ignores ancestor bounds.",
                "is_correct": True,
                "misconception": None,
                "feedback": "Correct!",
            },
            {
                "id": "B",
                "text": "Empty trees are invalid.",
                "is_correct": False,
                "misconception": "base_case_confusion",
                "feedback": "Not quite.",
            },
        ],
        concept_tested="BST Subtree Invariants",
        difficulty="Simple",
        question_type="diagnostic",
        created_at=datetime.now(timezone.utc),
    )

    serialized = QuestionOut.model_validate(question_orm).model_dump()

    assert len(serialized["options"]) == 2
    for opt in serialized["options"]:
        assert set(opt.keys()) == {"id", "text"}
        assert "is_correct" not in opt
        assert "misconception" not in opt
        assert "feedback" not in opt


@pytest.mark.parametrize(
    "builder",
    [
        lambda: OnboardingRequest(daily_study_hours=0.0),
        lambda: OnboardingRequest(daily_study_hours=24.0),
        lambda: TaskCreate(title="Valid Task", duration_minutes=0),
        lambda: TaskUpdate(status="done"),
        lambda: StrategyExperimentCreate(
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=85.0,
            clarity_rating=6,
            followup_correct=True,
        ),
        lambda: StrategyExperimentCreate(
            skill_id="bst_invariants",
            strategy_type="worked_example",
            retention_score=101.0,
            clarity_rating=4,
            followup_correct=True,
        ),
        lambda: StrategyExperimentCreate(
            skill_id="bst_invariants",
            strategy_type="invalid_strategy",
            retention_score=70.0,
            clarity_rating=4,
            followup_correct=True,
        ),
        lambda: AssessmentSubmitRequest(
            skill_id="bst_invariants",
            question_id="q_bst_1",
            selected_option_id="A",
            time_spent_ms=-1,
        ),
        lambda: ReflectionCreate(
            what_understood="   ",
            what_helped="Diagrams",
            best_approach="Worked examples",
            next_step="Practice code",
        ),
    ],
)
def test_boundary_and_literal_guards(builder) -> None:
    """Pydantic rejects out-of-range numbers, invalid enums, and blank entries."""
    with pytest.raises(ValidationError):
        builder()


def test_empty_task_update_rejected() -> None:
    """TaskUpdate must fail when all optional patch fields are None."""
    with pytest.raises(ValidationError):
        TaskUpdate()


def test_onboarding_whitespace_normalization() -> None:
    """String lists in OnboardingRequest trim whitespace and drop empty entries."""
    req = OnboardingRequest(
        goals=["  Learn Trees  ", "   ", ""],
        comfortable_subjects=[" Arrays ", "\t"],
        hard_topics=["", "  DP Memoization  "],
        planning_barriers=["  Too large  ", "   "],
    )

    assert req.goals == ["Learn Trees"]
    assert req.comfortable_subjects == ["Arrays"]
    assert req.hard_topics == ["DP Memoization"]
    assert req.planning_barriers == ["Too large"]


def test_orm_round_trip_serialization() -> None:
    """Output schemas validate directly from in-memory SQLAlchemy ORM instances."""
    now = datetime.now(timezone.utc)
    user_id = uuid.uuid4()

    profile_orm = LearnerProfile(
        id=uuid.uuid4(),
        user_id=user_id,
        current_study="Computer Science",
        goals=["Master BSTs"],
        comfortable_subjects=["Arrays"],
        hard_topics=["Recursion"],
        stuck_reaction="Re-reading notes",
        difficulty_type="application",
        preferred_format="worked_example",
        daily_study_hours=2.0,
        schedule_preference="flexible",
        planning_barriers=["Unsure where to start"],
        academic_baseline={"target_role": "SWE Intern"},
        current_cycle_stage=3,
        updated_at=now,
    )
    profile_out = ProfileOut.model_validate(profile_orm)
    assert profile_out.user_id == user_id
    assert profile_out.current_cycle_stage == 3

    task_orm = StudyTask(
        id=uuid.uuid4(),
        user_id=user_id,
        skill_id="bst_invariants",
        title="Trace counter-example",
        duration_minutes=15,
        goal_label="Interview Prep",
        status="pending",
        scheduled_date="Today",
        barrier_reason=None,
        adjustment_suggested=None,
        created_at=now,
    )
    task_out = TaskOut.model_validate(task_orm)
    assert task_out.duration_minutes == 15
    assert task_out.skill_id == "bst_invariants"

    skill_orm = Skill(
        id="bst_invariants",
        subject="Data Structures",
        title="BST Subtree Bounds",
        description="Left smaller, right bigger.",
        difficulty="Beginner",
        estimated_minutes=10,
        prerequisites=["recursion_basics"],
    )
    assert SkillOut.model_validate(skill_orm).id == "bst_invariants"

    state_orm = UserSkillState(
        id=uuid.uuid4(),
        user_id=user_id,
        skill_id="bst_invariants",
        mastery_score=75.0,
        evidence_count=2,
        status="developing",
        last_assessed_at=now,
    )
    assert UserSkillStateOut.model_validate(state_orm).mastery_score == 75.0

    exp_orm = StrategyExperiment(
        id=uuid.uuid4(),
        user_id=user_id,
        skill_id="bst_invariants",
        strategy_type="visual_diagram",
        retention_score=88.0,
        clarity_rating=5,
        followup_correct=True,
        notes="Helped immediately",
        created_at=now,
    )
    assert StrategyExperimentOut.model_validate(exp_orm).clarity_rating == 5

    ref_orm = Reflection(
        id=uuid.uuid4(),
        user_id=user_id,
        what_understood="Interval bounds propagate down.",
        what_helped="Visual diagram.",
        best_approach="Worked examples.",
        next_step="Solve 2 more BST problems.",
        created_at=now,
    )
    assert ReflectionOut.model_validate(ref_orm).user_id == user_id
