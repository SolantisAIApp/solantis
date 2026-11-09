"""Edge functions that route a run after a node set an error."""

from collections.abc import Callable

from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    PipelineBuilderState,
)


def route_on_error(
    next_node: str, error_node: str = '__end__'
) -> Callable[[FillGraphState | PipelineBuilderState], str]:
    """Build a router that follows a node and goes on to the next node, or
    to the error node when the node set an error.

    Args:
        next_node: The node that runs after a success, e.g. "translator".
        error_node: The node that runs after an error, e.g.
            "graph_output_handler"; "__end__" ends the graph.

    Returns:
        The router, a function of the state that returns next_node or
        error_node.
    """

    def route(state: FillGraphState | PipelineBuilderState) -> str:
        return error_node if state.error is not None else next_node

    return route
