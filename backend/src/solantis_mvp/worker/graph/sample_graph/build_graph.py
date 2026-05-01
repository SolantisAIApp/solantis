from typing import Optional

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.redis.checkpointer import get_checkpointer
from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.worker.edges.imputation_core import (
    route_imputation_core_result,
)
from solantis_mvp.worker.graph.imputation_core.build_subgraph import (
    build_imputation_core_subgraph,
)
from solantis_mvp.worker.nodes.confidence_scorer import confidence_scorer
from solantis_mvp.worker.nodes.graph_output_handler import (
    graph_output_handler,
)
from solantis_mvp.worker.nodes.load_null_profiler import load_null_profiler
from solantis_mvp.worker.nodes.profiler import profiler
from solantis_mvp.worker.nodes.sampler import sampler
from solantis_mvp.worker.schemas.context import ContextSchema
from solantis_mvp.worker.schemas.state import SampleGraphState

# module-level cache so the graph is built once per worker process
_graph: Optional[Runnable] = None


def build_sample_graph(
    redis_settings: RedisSettings,
    *,
    debug: bool = True,
) -> Runnable:
    """Build the sample imputation graph."""
    global _graph
    if _graph is not None:
        return _graph

    builder = StateGraph(SampleGraphState, context_schema=ContextSchema)

    # preprocessing
    builder.add_node('load_null_profiler', load_null_profiler)
    builder.add_node('profiler', profiler)
    builder.add_node('sampler', sampler)

    # core imputation — compiled subgraph as a single node
    builder.add_node('imputation_core', build_imputation_core_subgraph())

    # postprocessing
    builder.add_node('confidence_scorer', confidence_scorer)
    builder.add_node('graph_output_handler', graph_output_handler)

    builder.set_entry_point('load_null_profiler')
    builder.add_edge('load_null_profiler', 'profiler')
    builder.add_edge('profiler', 'sampler')
    builder.add_edge('sampler', 'imputation_core')
    builder.add_conditional_edges(
        'imputation_core',
        route_imputation_core_result,
        {
            # happy path: subgraph produced an imputed dataset, score it
            'confidence_scorer': 'confidence_scorer',
            # nothing to score: skip scoring and render error response
            'graph_output_handler': 'graph_output_handler',
        },
    )
    builder.add_edge('confidence_scorer', 'graph_output_handler')
    builder.add_edge('graph_output_handler', END)

    checkpointer = get_checkpointer(redis_settings)
    _graph = builder.compile(checkpointer=checkpointer, debug=debug)
    return _graph
