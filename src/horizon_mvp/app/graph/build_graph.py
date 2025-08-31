from typing import Optional

from langchain_core.runnables import Runnable
from langgraph.graph import StateGraph

from horizon_mvp.app.nodes.load_null_report import load_null_report
from horizon_mvp.app.schemas.state import ContextSchema, OverallState
from horizon_mvp.redis.checkpointer import (
    get_checkpointer,  # configures checkpointer
)
from horizon_mvp.redis.config import RedisSettings

# create module level cache to reuse graph if already built in process
_graph: Optional[Runnable] = None


def build_graph(
    redis_settings: RedisSettings,  # to pass to checkpointer for config
    *,
    debug: bool = True,
) -> Runnable:
    """Build the graph.

    Returns a Runnable graph.
    """
    global _graph
    # if graph is already built, return it
    if _graph is None:
        # build the graph if it's not already built
        builder = StateGraph(OverallState, context_schema=ContextSchema)
        builder.add_node('load_null_report', load_null_report)
        builder.set_entry_point('load_null_report')
        builder.set_finish_point('load_null_report')

        checkpointer = get_checkpointer(redis_settings)
        _graph = builder.compile(checkpointer=checkpointer, debug=debug)

    return _graph
