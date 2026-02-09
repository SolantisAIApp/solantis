from typing import Optional

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import tools_condition

from horizon_mvp.redis.checkpointer import (
    get_checkpointer,  # configures checkpointer
)
from horizon_mvp.redis.config import RedisSettings
from horizon_mvp.worker.nodes.confidence_scorer import confidence_scorer
from horizon_mvp.worker.nodes.executor import executor
from horizon_mvp.worker.nodes.graph_response_builder import (
    graph_response_builder,
)
from horizon_mvp.worker.nodes.load_null_profiler import load_null_profiler
from horizon_mvp.worker.nodes.planner import planner
from horizon_mvp.worker.nodes.profiler import profiler
from horizon_mvp.worker.nodes.prompt_builder import prompt_builder
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState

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
        builder = StateGraph(GraphState, context_schema=ContextSchema)

        # add nodes to the graph
        builder.add_node('load_null_profiler', load_null_profiler)
        builder.add_node('profiler', profiler)
        builder.add_node('prompt_builder', prompt_builder)
        builder.add_node('planner', planner)
        builder.add_node('executor', executor)
        builder.add_node('confidence_scorer', confidence_scorer)
        builder.add_node(
            'graph_response_builder',
            graph_response_builder,
        )

        # set entry point
        builder.set_entry_point('load_null_profiler')

        # Commented to save costs/time while testing profiling node
        # Remove when testing confidence_scorer node
        builder.add_edge('load_null_profiler', 'profiler')

        # for now connect the profiler to the prompt_builder
        # will be changed in V1 when more nodes are added for now use a
        # direct edge, so profiler always routes to prompt_builder
        builder.add_edge('profiler', 'prompt_builder')

        # add an edge from the prompt_builder to the planner so it can prepare
        # the prompts for the planner
        builder.add_edge('prompt_builder', 'planner')

        # for now add a conditional edge from the planner to the executor so
        # the planner will route to the executor only in case of tool calls
        # if there are no tool calls, the planner will end the graph run

        builder.add_conditional_edges(
            'planner',
            tools_condition,
            {
                'tools': 'executor',  # tools_condition returns 'tools'
                END: 'confidence_scorer',  # tools_condition returns END
            },
        )

        # add an edge from the executor to the planner to return the results
        # back to the planner
        builder.add_edge('executor', 'planner')
        builder.add_edge('confidence_scorer', 'graph_response_builder')
        builder.add_edge('graph_response_builder', END)

        checkpointer = get_checkpointer(redis_settings)
        _graph = builder.compile(checkpointer=checkpointer, debug=debug)

    return _graph
