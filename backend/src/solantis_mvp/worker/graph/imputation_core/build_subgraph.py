from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.worker.edges.imputation_core_subgraph import (
    route_planner_error_or_review,
)
from solantis_mvp.worker.nodes.planner import planner
from solantis_mvp.worker.schemas.state import ImputationCoreState


def _plan_reviewer_stub(_state: ImputationCoreState) -> dict[str, object]:
    """Passthrough stub — will be replaced by the real plan reviewer node."""
    return {}


def build_imputation_core_subgraph() -> Runnable:
    """Build the imputation core subgraph.

    Inputs and outputs share field names with SampleGraphState so state
    passes through automatically via the LangGraph shared-state pattern.
    """
    builder = StateGraph(ImputationCoreState)
    builder.add_node('planner', planner)
    # stub returns an untyped empty dict; drop the ignore once the real
    # plan_reviewer node (with a typed partial-state return) lands
    builder.add_node('plan_reviewer', _plan_reviewer_stub)  # type: ignore[arg-type]

    builder.set_entry_point('planner')
    builder.add_conditional_edges(
        'planner',
        route_planner_error_or_review,
        {
            'plan_reviewer': 'plan_reviewer',
            '__end__': END,
        },
    )
    builder.add_edge('plan_reviewer', END)

    return builder.compile()
