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
        next_node: The node that runs after a success, e.g. "plan_translator".
        error_node: The node that runs after an error, e.g.
            "graph_output_handler"; "__end__" ends the graph.

    Returns:
        The router, a function of the state that returns next_node or
        error_node.
    """

    def check_for_error(state: FillGraphState | PipelineBuilderState) -> str:
        """Pick the node to run next, after the node this check follows.

        LangGraph calls this with the state each time that node finishes.
        It keeps the next_node and error_node of the route_on_error call
        that made it, and LangGraph names its trace entry after it.

        Args:
            state: The graph state after the node ran.

        Returns:
            error_node when the node set an error, else next_node.
        """
        return error_node if state.error is not None else next_node

    return check_for_error
