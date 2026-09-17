from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.worker.edges.pipeline_builder_subgraph import (
    route_planner_error_or_review,
)
from solantis_mvp.worker.nodes.coding_engineer import coding_engineer
from solantis_mvp.worker.nodes.executor import executor
from solantis_mvp.worker.nodes.plan_reviewer import plan_reviewer
from solantis_mvp.worker.nodes.planner import planner
from solantis_mvp.worker.nodes.step_dispatcher import step_dispatcher
from solantis_mvp.worker.nodes.templating_engineer import templating_engineer
from solantis_mvp.worker.schemas.state import ImputationCoreState


def build_imputation_core_subgraph() -> Runnable:
    """Build the imputation core subgraph.

    Inputs and outputs share field names with SampleGraphState so state
    passes through automatically via the LangGraph shared-state pattern.
    """
    builder = StateGraph(ImputationCoreState)
    builder.add_node('planner', planner)
    builder.add_node('plan_reviewer', plan_reviewer)
    # step_dispatcher returns a Command with routing baked in — declare
    # its possible destinations so LangGraph can validate edges
    builder.add_node(
        'step_dispatcher',
        step_dispatcher,
        destinations=('templating_engineer', END),
    )
    # templating_engineer, coding_engineer, and executor receive
    # StepWorkerState via Send, not the parent ImputationCoreState,
    # so their signatures don't match what StateGraph.add_node expects.
    builder.add_node(
        'templating_engineer',
        templating_engineer,  # type: ignore[arg-type]
        destinations=('coding_engineer', 'executor', 'step_dispatcher'),
    )
    # coding_engineer always routes to executor via Command
    builder.add_node(
        'coding_engineer',
        coding_engineer,  # type: ignore[arg-type]
        destinations=('executor',),
    )
    # executor routes to step_dispatcher on success or final failure,
    # or back to coding_engineer for correction
    builder.add_node(
        'executor',
        executor,  # type: ignore[arg-type]
        destinations=('coding_engineer', 'step_dispatcher'),
    )

    builder.set_entry_point('planner')
    builder.add_conditional_edges(
        'planner',
        route_planner_error_or_review,
        {
            'plan_reviewer': 'plan_reviewer',  # in case of success
            '__end__': END,  # in case of error
        },
    )
    builder.add_edge('plan_reviewer', 'step_dispatcher')

    return builder.compile()
