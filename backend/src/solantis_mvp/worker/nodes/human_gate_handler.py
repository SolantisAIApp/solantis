"""Gate node that pauses the run and asks the user to approve the plan."""

import logging
from typing import TypedDict

from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.schemas.plan import Plan
from solantis_mvp.worker.schemas.state import GraphError, PipelineBuilderState
from solantis_mvp.worker.schemas.step_execution import StepStatus

log = logging.getLogger('solantis.graph')


class HumanGateHandlerOutput(TypedDict, total=False):
    """Partial state update returned by the human gate handler node.

    It holds either plan, step_statuses and gate_counts (approved) or
    error alone, never both; total=False lets each return leave out the
    other keys.
    """

    plan: Plan
    step_statuses: list[StepStatus]
    gate_counts: dict[str, int]
    error: GraphError


@measure_node_runtime('human_gate_handler')
def human_gate_handler(state: PipelineBuilderState) -> HumanGateHandlerOutput:
    """Ask the user to approve the pending plan before any step runs.

    The node runs twice per gate. The first run pauses the run at
    interrupt() with the plan_approval payload. When the user replies,
    LangGraph runs the node again from the top, and interrupt() returns
    the reply.

    Args:
        state: Current PipelineBuilderState with a planner-emitted
            pending_plan.

    Returns:
        On approval, the approved plan, a pending StepStatus per step and
        the raised gate count, e.g. {'plan': Plan, 'step_statuses':
        [StepStatus(step_id='step_1', status='pending')], 'gate_counts':
        {'plan_approval': 1}}. Otherwise {'error': GraphError}.
    """
    raise NotImplementedError
