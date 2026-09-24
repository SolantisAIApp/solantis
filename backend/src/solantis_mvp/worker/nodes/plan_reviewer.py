"""Plan reviewer node for the pipeline builder subgraph.

TODO: stub — this node currently auto-approves every plan the planner
emits without any review logic. Replace with a real plan_reviewer node
that inspects pending_plan, optionally rejects with
plan_review_feedback (routing back to the planner), and only writes
plan + initial step_statuses on approval.
"""

import logging
from typing import TypedDict

from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.schemas.recovery_plan import PlanUnion
from solantis_mvp.worker.schemas.state import GraphError, PipelineBuilderState
from solantis_mvp.worker.schemas.step_execution import StepStatus

log = logging.getLogger('solantis.graph')


class PlanReviewerOutput(TypedDict, total=False):
    """Partial state update returned by the plan reviewer node."""

    plan: PlanUnion
    step_statuses: list[StepStatus]
    error: GraphError


@measure_node_runtime('plan_reviewer')
def plan_reviewer(state: PipelineBuilderState) -> PlanReviewerOutput:
    """Approve the pending plan and initialize per-step status tracking.

    Promotes pending_plan to plan and creates a pending StepStatus for
    every step in the plan so the step dispatcher can start dispatching.

    Args:
        state: Current PipelineBuilderState with a planner-emitted
            pending_plan.

    Returns:
        Dict updating state with the approved plan and a list of
        StepStatus entries (one per step, all pending), or an error if
        no pending_plan is present.
    """
    # guard — the planner should always populate pending_plan before
    # this node runs; if not, fail the subgraph with a structured error
    if state.pending_plan is None:
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='plan_reviewer',
                reason='pending_plan is not set on state',
                attempts_made=0,
            )
        }

    # TODO: replace this auto-approval with real review logic (agent) check
    # that inspects pending_plan and either
    # approves it (the path below) or rejects it by writing
    # plan_review_feedback and routing back to the planner for a
    # revised plan. Only proceed to populate step_statuses on approval.
    initial_statuses = [
        StepStatus(step_id=step.step_id, status='pending')
        for step in state.pending_plan.steps
    ]
    log.info(
        '✅ [plan_reviewer] auto-approved plan: %d steps',
        len(state.pending_plan.steps),
    )
    # promote pending_plan to plan and seed the step status tracker
    return {
        'plan': state.pending_plan,
        'step_statuses': initial_statuses,
    }
