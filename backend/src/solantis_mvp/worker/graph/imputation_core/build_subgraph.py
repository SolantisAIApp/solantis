from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.worker.schemas.state import ImputationCoreState


def _passthrough(_state: ImputationCoreState) -> dict:
    return {}


def build_imputation_core_subgraph() -> Runnable:
    """Build the imputation core subgraph.

    Inputs and outputs share field names with SampleGraphState so state
    passes through automatically via the LangGraph shared-state pattern.
    """
    # TODO: stub — produces no imputation, cannot go to prod; replace
    # passthrough with the real planner/engineer/executor/QC nodes.
    builder = StateGraph(ImputationCoreState)
    builder.add_node('passthrough', _passthrough)
    builder.set_entry_point('passthrough')
    builder.add_edge('passthrough', END)
    return builder.compile()
