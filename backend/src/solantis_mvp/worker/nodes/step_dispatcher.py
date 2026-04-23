"""Step dispatcher node for the imputation core subgraph.

Reads the approved plan and the per-step execution tracker, then makes
one of three routing decisions:
1. Any step failed — terminate the subgraph with a structured error
2. All steps completed — write the final dataset uri and terminate.
3. Otherwise — resolve input and output dataset uris for every ready
   step, flip their status to in_progress, and dispatch them to the
   templating engineer for execution.
"""

import logging

from langgraph.graph import END
from langgraph.types import Command, Send

from solantis_mvp.helpers.file_storage import (
    download_s3_to_tmp,
    s3_uri_to_key,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.step_dispatch import (
    find_ready_steps,
    resolve_input_uri,
)
from solantis_mvp.worker.schemas.state import GraphError, ImputationCoreState
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('horizon.graph')


def step_dispatcher(state: ImputationCoreState) -> Command:
    """Decide what to do next for the current plan execution.

    Checks for failed steps first, then for global completion, then
    dispatches any steps that are ready to run. Each dispatched step
    has its input/output dataset uris resolved and its status flipped
    to in_progress in the parent state.

    Args:
        state: Current ImputationCoreState with plan, step_statuses,
            target_dataset_uri, and run_id populated.

    Returns:
        A LangGraph Command — either terminating the subgraph (with an
        error or the final dataset uri) or dispatching one or more
        ready steps to the templating engineer via Send.
    """
    # branch 1 — any step failed: terminate the subgraph with a
    # structured error. TODO: for MVP failed steps end the run; post-
    # MVP (#390) they should route back to the planner for replanning.
    failed_statuses = [
        step_status
        for step_status in state.step_statuses
        if step_status.status == 'failed'
    ]
    if failed_statuses:
        first_failed = failed_statuses[0]
        log.warning(
            '❌ [step_dispatcher] step %r failed — terminating subgraph',
            first_failed.step_id,
        )
        return Command(
            update={
                'error': GraphError(
                    error_type='code_failure',
                    source_node='executor',
                    step_id=first_failed.step_id,
                    reason=(
                        first_failed.error_details
                        or 'no error details provided'
                    ),
                    attempts_made=first_failed.attempts,
                )
            },
            goto=END,
        )

    # branch 2 — every step has completed: write the final dataset uri
    # from the last step in the plan and terminate. TODO: post-MVP
    # (#349) this should route to quality_controller instead of END.
    if state.step_statuses and all(
        step_status.status == 'completed' for step_status in state.step_statuses
    ):
        if state.plan is None:
            raise ValueError(
                'step_statuses all completed but plan is missing on state'
            )
        last_step = state.plan.steps[-1]
        last_status = next(
            step_status
            for step_status in state.step_statuses
            if step_status.step_id == last_step.step_id
        )
        if last_status.output_dataset_uri is None:
            raise ValueError(
                f'final step {last_step.step_id!r} completed without '
                'output_dataset_uri'
            )
        # Download the final output from S3 to /tmp/ so downstream
        # nodes (confidence_scorer, graph_output_handler) read locally.
        final_local_path = download_s3_to_tmp(
            s3_uri_to_key(last_status.output_dataset_uri),
            app_settings.aws_data_bucket,
        )
        log.info(
            '🏁 [step_dispatcher] all steps completed — final uri: %s',
            final_local_path,
        )
        return Command(
            update={'imputed_dataset_uri': final_local_path},
            goto=END,
        )

    # branch 3 — dispatch every ready step to the templating engineer.
    if state.run_id is None or state.user_id is None:
        raise ValueError(
            'run_id and user_id must be set on state — cannot dispatch steps'
        )

    # get ready list[ImputationStep]
    ready_steps = find_ready_steps(state)
    if not ready_steps:
        # should not happen, so raise an error
        raise RuntimeError(
            'step_dispatcher invoked with no failed, ready, or fully '
            'completed steps — subgraph would stall here'
        )

    if state.dataset_profile is None:
        log.warning(
            '⚠️  [step_dispatcher] dataset_profile is not set — '
            'workers will scaffold notebooks without a dataset profile cell'
        )

    sends: list[Send] = []
    status_updates: list[StepStatus] = []
    for ready_step in ready_steps:
        # build a copy of ImputationStep, with existing fields and the step's
        # input_dataset_uri and output_dataset_uri
        dispatched_step = ready_step.model_copy(
            update={
                'input_dataset_uri': resolve_input_uri(ready_step, state),
                'output_dataset_uri': (
                    f's3://{app_settings.aws_data_bucket}/'
                    f'{state.user_id}/{state.run_id}/{state.graph_mode}/'
                    f'intermediary/'
                    f'{ready_step.step_id}_{state.run_id}.parquet'
                ),
            }
        )
        # initialize worker state with ImputationStep definition and the
        # dataset profile propagated from parent state
        worker_state = StepWorkerState(
            step=dispatched_step,
            run_id=state.run_id,
            user_id=state.user_id,
            graph_mode=state.graph_mode,
            dataset_profile=state.dataset_profile,
            sources_metadata=state.sources_metadata or [],
        )

        # append Send for one imputation step to batch for scheduled sends
        sends.append(Send('templating_engineer', worker_state))
        # flip this step's status to in_progress in step_statuses
        # so a subsequent dispatcher invocation does not re-dispatch it
        status_updates.append(
            StepStatus(step_id=ready_step.step_id, status='in_progress')
        )
        log.info(
            '🚀 [step_dispatcher] dispatching step %r: %s → %s',
            ready_step.step_id,
            dispatched_step.input_dataset_uri,
            dispatched_step.output_dataset_uri,
        )
    # dispatch all ready steps in the sends list to the templating engineer
    # and update their step statuses to 'in progress'
    return Command(
        update={'step_statuses': status_updates},
        goto=sends,  # dispatch all ready steps to the templating engineer
    )
