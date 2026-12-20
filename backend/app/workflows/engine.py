import time
from typing import Callable, Generic, Literal, TypeVar

from pydantic import BaseModel

END = "__END__"
PAUSE = "__PAUSE__"
_RESERVED_NODE_NAMES = {END, PAUSE}

StateT = TypeVar("StateT", bound=BaseModel)
CtxT = TypeVar("CtxT")


class WorkflowStepEvent(BaseModel):
    step_index: int
    node_name: str
    next_node: str
    duration_ms: float


class WorkflowExecutionResult(BaseModel, Generic[StateT]):
    status: Literal["completed", "paused", "max_steps_reached"]
    current_node: str
    state: StateT
    steps_executed: int
    trace: list[WorkflowStepEvent]


class WorkflowGraph(Generic[StateT, CtxT]):
    """Pure-Python deterministic directed state-graph runner over Pydantic states."""

    def __init__(self) -> None:
        self._nodes: dict[str, Callable[[StateT, CtxT], StateT]] = {}
        self._edges: dict[str, str] = {}
        self._conditional_edges: dict[str, Callable[[StateT], str]] = {}
        self._entry_point: str | None = None

    def set_entry_point(self, name: str) -> "WorkflowGraph[StateT, CtxT]":
        self._entry_point = name
        return self

    def add_node(
        self,
        name: str,
        fn: Callable[[StateT, CtxT], StateT],
    ) -> "WorkflowGraph[StateT, CtxT]":
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Node name cannot be empty.")
        if cleaned in _RESERVED_NODE_NAMES:
            raise ValueError(f"Node name '{cleaned}' is reserved.")
        if cleaned in self._nodes:
            raise ValueError(f"Node '{cleaned}' is already registered.")
        self._nodes[cleaned] = fn
        return self

    def add_edge(self, source: str, target: str) -> "WorkflowGraph[StateT, CtxT]":
        if source in self._conditional_edges:
            raise ValueError(
                f"Node '{source}' already has conditional edges; cannot also add static edge."
            )
        if source in self._edges:
            raise ValueError(f"Node '{source}' already has a static outgoing edge.")
        self._edges[source] = target
        return self

    def add_conditional_edges(
        self,
        source: str,
        router: Callable[[StateT], str],
    ) -> "WorkflowGraph[StateT, CtxT]":
        if source in self._edges:
            raise ValueError(
                f"Node '{source}' already has a static edge; cannot also add conditional edges."
            )
        if source in self._conditional_edges:
            raise ValueError(f"Node '{source}' already has conditional outgoing edges.")
        self._conditional_edges[source] = router
        return self

    def validate(self) -> None:
        if self._entry_point is None or self._entry_point not in self._nodes:
            raise ValueError(
                f"Invalid or missing entry point '{self._entry_point}'."
            )

        for source, target in self._edges.items():
            if source not in self._nodes:
                raise ValueError(f"Edge source '{source}' is not a registered node.")
            if target not in self._nodes and target not in _RESERVED_NODE_NAMES:
                raise ValueError(
                    f"Edge target '{target}' from '{source}' is not registered."
                )

        for source in self._conditional_edges:
            if source not in self._nodes:
                raise ValueError(
                    f"Conditional edge source '{source}' is not a registered node."
                )
            if source in self._edges:
                raise ValueError(
                    f"Node '{source}' cannot have both static and conditional edges."
                )

    def compile(self) -> "WorkflowGraph[StateT, CtxT]":
        self.validate()
        return self

    def run(
        self,
        initial_state: StateT,
        ctx: CtxT,
        *,
        start_node: str | None = None,
        max_steps: int = 12,
    ) -> WorkflowExecutionResult[StateT]:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1.")

        self.validate()
        assert self._entry_point is not None

        current_node = start_node or self._entry_point
        if current_node not in self._nodes and current_node not in _RESERVED_NODE_NAMES:
            raise ValueError(f"Unknown start_node '{current_node}'.")

        state = initial_state.model_copy(deep=True)
        trace: list[WorkflowStepEvent] = []
        steps_executed = 0

        while current_node not in _RESERVED_NODE_NAMES:
            if steps_executed >= max_steps:
                return WorkflowExecutionResult(
                    status="max_steps_reached",
                    current_node=current_node,
                    state=state,
                    steps_executed=steps_executed,
                    trace=trace,
                )

            node_fn = self._nodes[current_node]
            start_time = time.perf_counter()
            state = node_fn(state, ctx)
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 3)

            if current_node in self._conditional_edges:
                next_node = self._conditional_edges[current_node](state)
            elif current_node in self._edges:
                next_node = self._edges[current_node]
            else:
                next_node = END

            if next_node not in self._nodes and next_node not in _RESERVED_NODE_NAMES:
                raise ValueError(
                    f"Node '{current_node}' routed to unknown target '{next_node}'."
                )

            steps_executed += 1
            trace.append(
                WorkflowStepEvent(
                    step_index=steps_executed,
                    node_name=current_node,
                    next_node=next_node,
                    duration_ms=duration_ms,
                )
            )
            current_node = next_node

        status: Literal["completed", "paused", "max_steps_reached"] = (
            "paused" if current_node == PAUSE else "completed"
        )
        return WorkflowExecutionResult(
            status=status,
            current_node=current_node,
            state=state,
            steps_executed=steps_executed,
            trace=trace,
        )
