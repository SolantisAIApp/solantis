"""Gate node that pauses the run and asks the user to approve the plan."""

import logging
from typing import TypedDict

from langgraph.types import interrupt
from pydantic import ValidationError

from solantis_mvp.schemas.gate_reply import GateReply
from solantis_mvp.schemas.graph_response import GateField, HumanGatePayload
from solantis_mvp.worker.helpers.cost_and_runtime import measure_node_runtime
from solantis_mvp.worker.schemas.human_gate import ReviewAnswer
from solantis_mvp.worker.schemas.plan import EnrichedPlan
from solantis_mvp.worker.schemas.state import GraphError, PipelineBuilderState
from solantis_mvp.worker.schemas.step_execution import StepStatus

log = logging.getLogger('solantis.graph')

# the reason the user sees for a reply the gate can't use; the details go
# to the log
UNSUPPORTED_REPLY_REASON = (
    'The reply to the plan could not be read. Start a new run.'
)


class HumanGateHandlerOutput(TypedDict, total=False):
    """Partial state update returned by the human gate handler node.

    It holds either plan, step_statuses and gate_counts (approved) or
    error alone, never both; total=False lets each return leave out the
    other keys.
    """

    plan: EnrichedPlan
    step_statuses: list[StepStatus]
    gate_counts: dict[str, int]
    error: GraphError


def build_unsupported_reply_error() -> HumanGateHandlerOutput:
    """Build the error for a reply the gate can't use.

    Returns:
        {'error': GraphError} with error_type 'input_failure' and the
        user-facing reason UNSUPPORTED_REPLY_REASON.
    """
    return {
        'error': GraphError(
            error_type='input_failure',
            source_node='human_gate_handler',
            reason=UNSUPPORTED_REPLY_REASON,
        )
    }


@measure_node_runtime('human_gate_handler')
def human_gate_handler(state: PipelineBuilderState) -> HumanGateHandlerOutput:
    """Ask the user to approve the pending plan before any step runs.

    LangGraph runs this node twice per gate. Without a reply yet,
    interrupt() pauses the run with the plan_approval payload. After the
    user replies, LangGraph runs the node again from the top, and
    interrupt() returns the reply.

    Args:
        state: Current PipelineBuilderState with a planner-emitted
            pending_plan and the user_plan from plan_translator.

    Returns:
        On approval, the approved plan, a pending StepStatus per step and
        the raised gate count, e.g. {'plan': EnrichedPlan, 'step_statuses':
        [StepStatus(step_id='step_1', status='pending')], 'gate_counts':
        {'plan_approval': 1}}. Otherwise {'error': GraphError}.
    """
    # the planner always sets pending_plan before this node, so a missing
    # one is a bug and ends the run with an error
    if state.pending_plan is None:
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='human_gate_handler',
                reason='the planner returned no plan',
            )
        }
    # plan_translator always sets user_plan before this node, so a missing
    # one is a bug too and ends the run with an error
    if state.user_plan is None:
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='human_gate_handler',
                reason='plan_translator returned no user plan',
            )
        }

    # count the plan reviews the user already answered in this run
    plan_review_count = state.gate_counts.get('plan_approval', 0)
    # number this gate, e.g. '{run_id}:plan_approval:1' for the first plan;
    # on resume the state is unchanged, so the node builds the same id
    interrupt_id = f'{state.run_id}:plan_approval:{plan_review_count + 1}'

    # build the plan approval question for the user
    payload = HumanGatePayload(
        gate_kind='plan_approval',
        interrupt_id=interrupt_id,
        message=(
            'Solantis has planned how to fill the missing values in your '
            'dataset. Read the plan below and approve it if it looks right.'
        ),
        # the one answer we need, the user's decision on the plan
        fields=[
            GateField(
                id='decision',
                type='review_decision',
                label='Should Solantis run this plan?',
                required=True,
            )
        ],
        # the plan the user reviews, in the version written for them
        data=state.user_plan.model_dump(mode='json'),
    )

    # without a reply yet, interrupt() saves the state and pauses the run
    # here; once the user replies, LangGraph runs this node again and
    # interrupt() returns the reply
    raw_reply = interrupt(payload.model_dump(mode='json'))

    # check the reply has the shape of a GateReply
    try:
        reply = GateReply.model_validate(raw_reply)
    except ValidationError as err:
        log.error('💬 [human_gate_handler] invalid reply %s', err)
        return build_unsupported_reply_error()
    # a reply to another gate, e.g. an older plan, can't decide this one
    if reply.interrupt_id != interrupt_id:
        log.error(
            '💬 [human_gate_handler] reply for %s, expected %s',
            reply.interrupt_id,
            interrupt_id,
        )
        return build_unsupported_reply_error()
    # check the reply holds a decision this gate supports
    try:
        answer = ReviewAnswer.model_validate(reply.values)
    except ValidationError as err:
        log.error('💬 [human_gate_handler] invalid reply values %s', err)
        return build_unsupported_reply_error()

    log.info(
        '💬 [human_gate_handler] %s decision=%s',
        interrupt_id,
        answer.decision,
    )
    # TODO: revise the plan from the user's feedback in #339
    if answer.decision == 'revise':
        return {
            'error': GraphError(
                error_type='input_failure',
                source_node='human_gate_handler',
                reason='Changing the plan is not available yet.',
            )
        }

    # the returned dict replaces the whole field, so copy the counts of the
    # other gate kinds and raise this one
    gate_counts = dict(state.gate_counts)
    gate_counts['plan_approval'] = plan_review_count + 1

    # the user approved, so get the plan ready for execution; the pending
    # plan becomes the plan, and every one of its steps is set to pending
    return {
        'plan': state.pending_plan,
        'step_statuses': [
            StepStatus(step_id=step.step_id, status='pending')
            for step in state.pending_plan.steps
        ],
        'gate_counts': gate_counts,
    }
