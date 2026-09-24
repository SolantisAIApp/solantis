"""Conditional edge functions for the pipeline builder subgraph.
Each function routes between nodes within the subgraph
based on state inspection.
"""

from solantis_mvp.worker.schemas.state import PipelineBuilderState


def route_planner_error_or_review(state: PipelineBuilderState) -> str:
    """Route after the planner node based on its output.

    Args:
        state: Current PipelineBuilderState after the planner ran.

    Returns:
        Next node name: 'plan_reviewer' on success, '__end__' if
        the planner produced an error.
    """
    if state.error is not None:
        return '__end__'
    return 'plan_reviewer'
