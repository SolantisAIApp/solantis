from typing import Optional

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.redis.checkpointer import get_checkpointer
from solantis_mvp.redis.config import RedisSettings

# NOTE: uncomment when removing the debug block below
# from solantis_mvp.worker.edges.imputation_core import (
#     route_imputation_core_result,
# )
from solantis_mvp.worker.graph.imputation_core.build_subgraph import (
    build_imputation_core_subgraph,
)
from solantis_mvp.worker.nodes.confidence_scorer import confidence_scorer
from solantis_mvp.worker.nodes.full_run_bootstrapper import (
    full_run_bootstrapper,
)
from solantis_mvp.worker.nodes.graph_output_handler import (
    graph_output_handler,
)
from solantis_mvp.worker.schemas.state import FullDatasetGraphState

# module-level cache so the graph is built once per worker process
_graph: Optional[Runnable] = None


def build_full_dataset_graph(
    redis_settings: RedisSettings,
    *,
    debug: bool = True,
) -> Runnable:
    """Build the full-dataset imputation graph."""
    global _graph
    if _graph is not None:
        return _graph

    builder = StateGraph(FullDatasetGraphState)

    # preprocessing: nullify confirmed markers + build dataset_profile
    # and missing_value_report on the full raw dataset
    builder.add_node('full_run_bootstrapper', full_run_bootstrapper)

    # core imputation — compiled subgraph as a single node, same
    # compiled subgraph used by the sample graph
    builder.add_node('imputation_core', build_imputation_core_subgraph())

    # postprocessing
    builder.add_node('confidence_scorer', confidence_scorer)
    builder.add_node('graph_output_handler', graph_output_handler)

    builder.set_entry_point('full_run_bootstrapper')
    builder.add_edge('full_run_bootstrapper', 'imputation_core')
    # TODO (#361 debug start): mock executor produces no real
    # imputations; confidence_scorer would score zero filled cells.
    # Skip it; graph_output_handler's scoring_result-is-None branch
    # returns FullRunResult with debug_plan only.
    builder.add_edge('imputation_core', 'graph_output_handler')
    # TODO (#361 debug end)
    # NOTE: uncomment when removing the debug block above
    # builder.add_conditional_edges(
    #     'imputation_core',
    #     route_imputation_core_result,
    #     {
    #         # happy path: subgraph produced an imputed dataset, score it
    #         'confidence_scorer': 'confidence_scorer',
    #         # error or stub passthrough: skip scoring, render response
    #         'graph_output_handler': 'graph_output_handler',
    #     },
    # )
    builder.add_edge('confidence_scorer', 'graph_output_handler')
    builder.add_edge('graph_output_handler', END)

    checkpointer = get_checkpointer(redis_settings)
    _graph = builder.compile(checkpointer=checkpointer, debug=debug)
    return _graph
