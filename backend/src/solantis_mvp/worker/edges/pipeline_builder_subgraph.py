"""Conditional edge functions for the pipeline builder subgraph.
Each function routes between nodes within the subgraph
based on state inspection.
"""

from solantis_mvp.worker.schemas.state import PipelineBuilderState


def route_planner_error_or_gate(state: PipelineBuilderState) -> str:
    """Route after the planner node based on its output.

    Args:
        state: Current PipelineBuilderState after the planner ran.

    Returns:
        Next node name: 'human_gate_handler' on success, '__end__' if
        the planner produced an error.
    """
    if state.error is not None:
        return '__end__'
    return 'human_gate_handler'


def route_gate_error_or_dispatch(state: PipelineBuilderState) -> str:
    """Route after the human gate handler node based on its output.

    Args:
        state: Current PipelineBuilderState after the user answered the
            gate.

    Returns:
        Next node name: 'step_dispatcher' when the user approved the
        plan, '__end__' when the gate set an error.
    """
    if state.error is not None:
        return '__end__'
    return 'step_dispatcher'
