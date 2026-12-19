"""Operator executor node: runs an operator step's notebook and handles
pass/fail routing.

On success, routes to step_dispatcher with status='completed'.
On failure with code_attempts below the limit, routes back to
engineer for correction. Once the limit is reached, routes
to step_dispatcher with status='failed'.
"""

import logging

from langgraph.types import Command, Send

from solantis_mvp.helpers.file_storage import build_notebook_s3_key
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.cost_and_runtime import (
    measure_node_runtime,
    record_notebook_costs,
)
from solantis_mvp.worker.helpers.notebook_executor import (
    mark_trace_entry_failed,
    open_step_trace_entry,
    run_notebook,
)
from solantis_mvp.worker.schemas.step_execution import (
    CodeAttempt,
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('solantis.graph')

# code attempts per step: the operator executor's run, then the engineer's
# fix; the engineer never sends a step back here, so reaching the limit is
# only a safety net that routes to step_dispatcher with status='failed'
MAX_CODE_ATTEMPTS = 2


@measure_node_runtime('operator_executor')
def operator_executor(worker_state: StepWorkerState) -> Command:
    """Run the operator step under the step's trace entry.

    Args:
        worker_state: StepWorkerState with notebook_uri set.

    Returns:
        What execute_operator_step returns.
    """
    with open_step_trace_entry(worker_state.step):
        return execute_operator_step(worker_state)


def execute_operator_step(worker_state: StepWorkerState) -> Command:
    """Execute the notebook and route based on the result.

    Args:
        worker_state: StepWorkerState with notebook_uri set.

    Returns:
        Command routing to step_dispatcher (success or final failure)
        or engineer (correctable failure).
    """
    step = worker_state.step

    if worker_state.notebook_uri is None:
        raise ValueError(
            f'step {step.step_id}: notebook_uri is not set — '
            'engineer must set it before operator_executor runs'
        )

    log.info(
        '🚀 [operator_executor] step=%r notebook=%r attempts_so_far=%d',
        step.step_id,
        worker_state.notebook_uri,
        len(worker_state.code_attempts),
    )

    # run all cells in the notebook including the output cell.
    # parameters override the defaults in the notebook's parameters
    # cell so the same notebook can be reused across runs with
    # different input/output paths.
    parameters = {
        'input_path': step.input_dataset_uri,
        'output_path': step.output_dataset_uri,
        'dataset_profile': (
            worker_state.dataset_profile.model_dump()
            if worker_state.dataset_profile is not None
            else None
        ),
    }

    result = run_notebook(
        notebook_uri=worker_state.notebook_uri,
        user_id=worker_state.user_id,
        run_id=worker_state.run_id,
        parameters=parameters,
    )
    # the notebook's LLM calls and web requests go to the run's cost table,
    # and the cells a web limit left empty to the step's status
    notebook_costs = result.pop('notebook_costs', None) or {}
    record_notebook_costs('operator_executor', notebook_costs)
    execution_passed = result.get('passed', False)
    execution_error = result.get('error', 'Unknown execution error')
    cell_index = result.get('cell_index', -1)

    if execution_passed:
        assert step.output_dataset_uri is not None
        # S3 URI of the clean input notebook (reusable template).
        # Not the _executed.ipynb, which is only for traceability.
        notebook_s3_uri = (
            f's3://{app_settings.aws_data_bucket}/'
            + build_notebook_s3_key(
                worker_state.notebook_uri,
                worker_state.user_id,
                worker_state.run_id,
            )
        )
        log.info(
            '✅ [operator_executor] step=%r notebook execution passed',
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
                        notebook_uri=notebook_s3_uri,
                        cells_over_limit=notebook_costs.get(
                            'cells_over_limit', 0
                        ),
                        limit=notebook_costs.get('limit'),
                    )
                ],
            },
        )

    # execution failed — decide whether to retry or give up
    updated_attempts = worker_state.code_attempts + [
        CodeAttempt(error=execution_error, cell_index=cell_index)
    ]

    if len(updated_attempts) < MAX_CODE_ATTEMPTS:
        # correctable failure — route back to engineer with
        # the error appended to code_attempts so it can compose
        # the correction prompt
        log.warning(
            '⚠️  [operator_executor] step=%r failed (attempt %d/%d), '
            'routing back to engineer: %s',
            step.step_id,
            len(updated_attempts),
            MAX_CODE_ATTEMPTS,
            execution_error[:200],
        )
        updated_state = worker_state.model_copy(
            update={'code_attempts': updated_attempts}
        )
        return Command(
            goto=Send('engineer', updated_state),
        )

    # retry limit reached — give up and signal failure to step_dispatcher
    log.error(
        '❌ [operator_executor] step=%r failed after %d attempts, '
        'giving up: %s',
        step.step_id,
        len(updated_attempts),
        execution_error[:200],
    )
    mark_trace_entry_failed(
        f'Execution failed in cell {cell_index}: {execution_error}'
    )
    return Command(
        goto='step_dispatcher',
        update={
            'step_statuses': [
                StepStatus(
                    step_id=step.step_id,
                    status='failed',
                    notebook_uri=worker_state.notebook_uri,
                    error_details=(
                        f'Execution failed in cell {cell_index}: '
                        f'{execution_error}'
                    ),
                )
            ],
        },
    )
