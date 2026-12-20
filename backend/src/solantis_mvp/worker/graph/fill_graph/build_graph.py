from typing import Optional

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from solantis_mvp.redis.checkpointer import get_checkpointer
from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.worker.edges.graph_error_routing import route_on_error
from solantis_mvp.worker.edges.subgraph_result_routing import (
    route_pipeline_builder_result,
)
from solantis_mvp.worker.graph.pipeline_builder.build_subgraph import (
    build_pipeline_builder,
)
from solantis_mvp.worker.nodes.confidence_scorer import confidence_scorer
from solantis_mvp.worker.nodes.graph_output_handler import (
    graph_output_handler,
)
from solantis_mvp.worker.nodes.load_null_profiler import load_null_profiler
from solantis_mvp.worker.nodes.profiler import profiler
from solantis_mvp.worker.nodes.sampler import sampler
from solantis_mvp.worker.nodes.translator import result_translator
from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    PipelineBuilderState,
)
from solantis_mvp.worker.schemas.step_execution import StepWorkerState

# module-level cache so the graph is built once per worker process
_graph: Optional[CompiledStateGraph] = None


def build_fill_graph(
    redis_settings: RedisSettings,
    *,
    debug: bool = True,
) -> CompiledStateGraph:
    """Build the fill graph."""
    global _graph
    if _graph is not None:
        return _graph

    builder = StateGraph(FillGraphState)

    # preprocessing
    builder.add_node('load_null_profiler', load_null_profiler)
    builder.add_node('profiler', profiler)
    builder.add_node('sampler', sampler)

    # core recovery — compiled subgraph as a single node
    builder.add_node('pipeline_builder', build_pipeline_builder())

    # postprocessing
    builder.add_node('confidence_scorer', confidence_scorer)
    # writes the result summary from the facts of the finished run
    builder.add_node('result_translator', result_translator)
    builder.add_node('graph_output_handler', graph_output_handler)

    builder.set_entry_point('load_null_profiler')
    # a dataset with no missing values has nothing to fill, so
    # load_null_profiler sets the no_missing_values error, and the run goes
    # straight to graph_output_handler, which shows it to the user
    builder.add_conditional_edges(
        'load_null_profiler',
        route_on_error('profiler', error_node='graph_output_handler'),
        {
            # happy path: the dataset has missing values to fill
            'profiler': 'profiler',
            # nothing to fill: skip the run and render the error response
            'graph_output_handler': 'graph_output_handler',
        },
    )
    builder.add_edge('profiler', 'sampler')
    builder.add_edge('sampler', 'pipeline_builder')
    builder.add_conditional_edges(
        'pipeline_builder',
        route_pipeline_builder_result,
        {
            # happy path: subgraph produced a recovered dataset, score it
            'confidence_scorer': 'confidence_scorer',
            # nothing to score: skip scoring and render error response
            'graph_output_handler': 'graph_output_handler',
        },
    )
    builder.add_edge('confidence_scorer', 'result_translator')
    builder.add_edge('result_translator', 'graph_output_handler')
    builder.add_edge('graph_output_handler', END)

    # the checkpointer only loads back the classes declared in the graph state
    checkpointer = get_checkpointer(
        redis_settings,
        (FillGraphState, PipelineBuilderState, StepWorkerState),
    )
    _graph = builder.compile(checkpointer=checkpointer, debug=debug)
    return _graph
