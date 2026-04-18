"""Executor node: runs the completed notebook and handles pass/fail routing.

On success, routes to step_dispatcher with status='completed'.
On failure with code_attempts < 2, routes back to coding_engineer
for correction. On second failure, routes to step_dispatcher with
status='failed'.
"""

import logging
import shutil

from langgraph.types import Command, Send

from solantis_mvp.worker.schemas.state import GraphError
from solantis_mvp.worker.schemas.step_execution import (
    CodeAttempt,
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('horizon.graph')

# maximum number of executor failures before giving up — on the
# second failure we route to step_dispatcher with status='failed'
# instead of routing back to coding_engineer
MAX_EXECUTOR_FAILURES = 2


def executor(worker_state: StepWorkerState) -> Command:
    """Execute the notebook and route based on the result.

    Args:
        worker_state: StepWorkerState with notebook_status='done'
            and notebook_uri set.

    Returns:
        Command routing to step_dispatcher (success or final failure)
        or coding_engineer (correctable failure).
    """
    step = worker_state.step

    log.info(
        '🚀 [executor] step=%r notebook=%r attempts_so_far=%d',
        step.step_id,
        worker_state.notebook_uri,
        len(worker_state.code_attempts),
    )

    # TODO: mock start — replace with real notebook execution via
    # run_notebook(notebook_uri, data_uris, stop_before_tag=None)
    # which runs the full notebook including the output cell.
    # For now, default to success and copy input to output so
    # downstream steps can read the file.
    execution_passed = True
    execution_error = 'Mock executor: notebook execution failed'
    if step.input_dataset_uri and step.output_dataset_uri:
        shutil.copyfile(step.input_dataset_uri, step.output_dataset_uri)
    # TODO: mock end

    if execution_passed:
        log.info(
            '✅ [executor] step=%r notebook execution passed',
            step.step_id,
        )
        return Command(
            goto='step_dispatcher',
            update={
                'step_statuses': [
                    StepStatus(
                        step_id=step.step_id,
                        # signals success to step_dispatcher
                        status='completed',
                        output_dataset_uri=step.output_dataset_uri,
                        notebook_uri=worker_state.notebook_uri,
                    )
                ],
            },
        )

    # execution failed — decide whether to retry or give up
    updated_attempts = worker_state.code_attempts + [
        CodeAttempt(error=execution_error)
    ]

    if len(updated_attempts) < MAX_EXECUTOR_FAILURES:
        # correctable failure — route back to coding_engineer with
        # the error appended to code_attempts so it can compose
        # the correction prompt
        log.warning(
            '⚠️  [executor] step=%r failed (attempt %d/%d), '
            'routing back to coding_engineer: %s',
            step.step_id,
            len(updated_attempts),
            MAX_EXECUTOR_FAILURES,
            execution_error[:200],
        )
        updated_state = worker_state.model_copy(
            update={'code_attempts': updated_attempts}
        )
        return Command(
            goto=Send('coding_engineer', updated_state),
        )

    # second failure — give up and signal failure to step_dispatcher
    log.error(
        '❌ [executor] step=%r failed after %d attempts, giving up: %s',
        step.step_id,
        len(updated_attempts),
        execution_error[:200],
    )
    return Command(
        goto='step_dispatcher',
        update={
            'step_statuses': [
                StepStatus(
                    step_id=step.step_id,
                    status='failed',
                    attempts=len(updated_attempts),
                    notebook_uri=worker_state.notebook_uri,
                )
            ],
            'error': GraphError(
                error_type='code_failure',
                source_node='executor',
                step_id=step.step_id,
                reason=f'notebook execution failed after '
                f'{len(updated_attempts)} attempts: {execution_error}',
                attempts_made=len(updated_attempts),
            ),
        },
    )
