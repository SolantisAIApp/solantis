from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.worker.edges.graph_error_routing import route_on_error
from solantis_mvp.worker.nodes.engineer import engineer
from solantis_mvp.worker.nodes.human_gate_handler import human_gate_handler
from solantis_mvp.worker.nodes.notebook_scaffolder import notebook_scaffolder
from solantis_mvp.worker.nodes.operator_executor import operator_executor
from solantis_mvp.worker.nodes.planner import planner
from solantis_mvp.worker.nodes.step_dispatcher import step_dispatcher
from solantis_mvp.worker.nodes.translator import plan_translator
from solantis_mvp.worker.schemas.state import PipelineBuilderState


def build_pipeline_builder() -> Runnable:
    """Build the pipeline builder subgraph.

    Inputs and outputs share field names with FillGraphState so state
    passes through automatically via the LangGraph shared-state pattern.
    """
    builder = StateGraph(PipelineBuilderState)
    builder.add_node('planner', planner)
    # writes the user-facing plan the gate shows
    builder.add_node('plan_translator', plan_translator)
    builder.add_node('human_gate_handler', human_gate_handler)
    # step_dispatcher returns a Command with routing baked in — declare
    # its possible destinations so LangGraph can validate edges
    builder.add_node(
        'step_dispatcher',
        step_dispatcher,
        destinations=('notebook_scaffolder', END),
    )
    # notebook_scaffolder, engineer, and operator_executor receive
    # StepWorkerState via Send, not the parent PipelineBuilderState,
    # so their signatures don't match what StateGraph.add_node expects.
    # notebook_scaffolder sends operator steps to operator_executor,
    # engineer steps to engineer, and failed builds to step_dispatcher
    builder.add_node(
        'notebook_scaffolder',
        notebook_scaffolder,  # type: ignore[arg-type]
        destinations=('engineer', 'operator_executor', 'step_dispatcher'),
    )
    # engineer routes to step_dispatcher with the step completed when
    # validate passed, or failed when no loop passed, via Command
    builder.add_node(
        'engineer',
        engineer,  # type: ignore[arg-type]
        destinations=('step_dispatcher',),
    )
    # operator_executor routes to step_dispatcher on success or final
    # failure, or back to engineer for correction
    builder.add_node(
        'operator_executor',
        operator_executor,  # type: ignore[arg-type]
        destinations=('engineer', 'step_dispatcher'),
    )

    builder.set_entry_point('planner')
    builder.add_conditional_edges(
        'planner',
        route_on_error('plan_translator'),
        {
            'plan_translator': 'plan_translator',  # in case of success
            '__end__': END,  # in case of error
        },
    )
    # TODO: a plan with no steps should skip the gate and end the run with a
    # "nothing to fill" final response carrying the user plan's left-empty
    # reasons, so no plan that fills nothing is ever approved
    builder.add_conditional_edges(
        'plan_translator',
        route_on_error('human_gate_handler'),
        {
            'human_gate_handler': 'human_gate_handler',  # in case of success
            '__end__': END,  # in case of error
        },
    )
    builder.add_conditional_edges(
        'human_gate_handler',
        route_on_error('step_dispatcher'),
        {
            'step_dispatcher': 'step_dispatcher',  # the user approved
            '__end__': END,  # in case of error
        },
    )

    return builder.compile()
