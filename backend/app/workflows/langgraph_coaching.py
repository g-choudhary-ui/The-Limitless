import operator
from typing import Annotated, Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.workflows.coaching_workflow import (
    CoachingWorkflowContext,
    CoachingWorkflowState,
    diagnose_profile,
    generate_intervention,
    investigate_misconception,
    plan_next_step,
    route_after_diagnosis,
    summarize_mastery,
)


class CoachingLangGraphState(TypedDict, total=False):
    """LangGraph state wrapping Limitless coaching controls, outputs, and reducer-backed trace."""

    # Controls
    target_skill_id: str | None
    goal_label: str
    auto_schedule: bool
    include_practice_question: bool
    mastery_threshold: float
    require_approval: bool
    approval_granted: bool | None
    custom_task_title: str | None
    custom_duration_minutes: int | None

    # Outputs
    diagnosed_skill_id: str | None
    diagnosed_skill_title: str | None
    mastery_probability: float
    retention_score: float
    recommended_format: str
    all_mastered: bool
    misconception_summary: str | None
    rag_answer: str | None
    rag_citations: list[dict[str, Any]]
    explanation_payload: dict[str, Any] | None
    practice_question: dict[str, Any] | None
    created_task: dict[str, Any] | None
    final_summary: str

    # Reducer appends each newly executed node once
    node_history: Annotated[list[str], operator.add]


def _run_phase7_node(
    state: CoachingLangGraphState,
    ctx: CoachingWorkflowContext,
    *,
    node_name: str,
    fn: Callable[[CoachingWorkflowState, CoachingWorkflowContext], CoachingWorkflowState],
    output_fields: tuple[str, ...],
) -> dict[str, Any]:
    """Execute an existing Phase 7 node without duplicating node_history under operator.add."""
    wf_state = CoachingWorkflowState.model_validate(state)
    updated = fn(wf_state, ctx)
    delta: dict[str, Any] = {field: getattr(updated, field) for field in output_fields}
    delta["node_history"] = [node_name]
    return delta


def _route_after_diagnosis(state: CoachingLangGraphState) -> str:
    return route_after_diagnosis(CoachingWorkflowState.model_validate(state))


def _route_after_intervention(state: CoachingLangGraphState) -> str:
    if state.get("require_approval") and state.get("approval_granted") is None:
        return "approval_gate"
    return "plan_next_step"


def approval_gate(state: CoachingLangGraphState) -> dict[str, Any]:
    """Pure, replay-safe HITL checkpoint pausing execution via LangGraph interrupt()."""
    skill_id = state.get("diagnosed_skill_id")
    skill_title = state.get("diagnosed_skill_title") or skill_id
    rec_format = state.get("recommended_format") or "worked_example"
    proposed_duration = state.get("custom_duration_minutes") or 25

    decision = interrupt(
        {
            "question": (
                f"Approve scheduling a {proposed_duration}-minute '{rec_format}' study task "
                f"for {skill_title}?"
            ),
            "skill_id": skill_id,
            "recommended_format": rec_format,
            "proposed_duration_minutes": proposed_duration,
        }
    )

    if isinstance(decision, bool):
        approved = decision
        custom_title = state.get("custom_task_title")
        custom_duration = state.get("custom_duration_minutes")
    elif isinstance(decision, dict):
        approved = bool(decision.get("approved", False))
        custom_title = (
            decision["custom_task_title"]
            if "custom_task_title" in decision
            else state.get("custom_task_title")
        )
        custom_duration = (
            decision["custom_duration_minutes"]
            if "custom_duration_minutes" in decision
            else state.get("custom_duration_minutes")
        )
    else:
        raise ValueError("Resume decision must be a bool or dict payload.")

    return {
        "approval_granted": approved,
        "custom_task_title": custom_title,
        "custom_duration_minutes": custom_duration,
        "node_history": ["approval_gate"],
    }


def build_langgraph_coaching_app(
    ctx: CoachingWorkflowContext,
    *,
    checkpointer: Any | None = None,
):
    """Compile Limitless's coaching workflow as a LangGraph StateGraph with closure-injected context."""

    def node_diagnose(state: CoachingLangGraphState) -> dict[str, Any]:
        return _run_phase7_node(
            state,
            ctx,
            node_name="diagnose_profile",
            fn=diagnose_profile,
            output_fields=(
                "diagnosed_skill_id",
                "diagnosed_skill_title",
                "mastery_probability",
                "retention_score",
                "recommended_format",
                "all_mastered",
            ),
        )

    def node_summarize(state: CoachingLangGraphState) -> dict[str, Any]:
        return _run_phase7_node(
            state,
            ctx,
            node_name="summarize_mastery",
            fn=summarize_mastery,
            output_fields=("final_summary",),
        )

    def node_investigate(state: CoachingLangGraphState) -> dict[str, Any]:
        return _run_phase7_node(
            state,
            ctx,
            node_name="investigate_misconception",
            fn=investigate_misconception,
            output_fields=("misconception_summary", "rag_answer", "rag_citations"),
        )

    def node_intervene(state: CoachingLangGraphState) -> dict[str, Any]:
        return _run_phase7_node(
            state,
            ctx,
            node_name="generate_intervention",
            fn=generate_intervention,
            output_fields=("explanation_payload", "practice_question"),
        )

    def node_plan(state: CoachingLangGraphState) -> dict[str, Any]:
        return _run_phase7_node(
            state,
            ctx,
            node_name="plan_next_step",
            fn=plan_next_step,
            output_fields=("created_task", "final_summary"),
        )

    builder: StateGraph[CoachingLangGraphState] = StateGraph(CoachingLangGraphState)
    builder.add_node("diagnose_profile", node_diagnose)
    builder.add_node("summarize_mastery", node_summarize)
    builder.add_node("investigate_misconception", node_investigate)
    builder.add_node("generate_intervention", node_intervene)
    builder.add_node("approval_gate", approval_gate)
    builder.add_node("plan_next_step", node_plan)

    builder.add_edge(START, "diagnose_profile")
    builder.add_conditional_edges(
        "diagnose_profile",
        _route_after_diagnosis,
        {
            "summarize_mastery": "summarize_mastery",
            "investigate_misconception": "investigate_misconception",
        },
    )
    builder.add_edge("summarize_mastery", END)
    builder.add_edge("investigate_misconception", "generate_intervention")
    builder.add_conditional_edges(
        "generate_intervention",
        _route_after_intervention,
        {
            "approval_gate": "approval_gate",
            "plan_next_step": "plan_next_step",
        },
    )
    builder.add_edge("approval_gate", "plan_next_step")
    builder.add_edge("plan_next_step", END)

    return builder.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())
