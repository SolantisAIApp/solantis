"""Notebook scaffolder node: builds each step's notebook and routes it."""

import logging

from celery.exceptions import SoftTimeLimitExceeded
from langgraph.types import Command, Send

from solantis_mvp.worker.helpers.cost_and_runtime import measure_node_runtime
from solantis_mvp.worker.helpers.notebook_builder import (
    build_step_notebook,
    insert_operator_cells,
    insert_seed_code_cell,
    insert_task_cell,
)
from solantis_mvp.worker.helpers.notebook_executor import (
    open_step_trace_entry,
)
from solantis_mvp.worker.helpers.operators import is_operator_step
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('solantis.graph')


@measure_node_runtime('notebook_scaffolder')
def notebook_scaffolder(worker_state: StepWorkerState) -> Command:
    """Build the step's notebook under the step's trace entry.

    Args:
        worker_state: StepWorkerState of the step.

    Returns:
        What scaffold_step_notebook returns.
    """
    with open_step_trace_entry(worker_state.step):
        return scaffold_step_notebook(worker_state)


def scaffold_step_notebook(worker_state: StepWorkerState) -> Command:
    """Build the step's notebook and send it to the node that runs it.

    Args:
        worker_state: StepWorkerState of the step, with its input and
            output dataset URIs set.

    Returns:
        Command sending the step to operator_executor or the engineer, or
        back to step_dispatcher as failed when its notebook could not
        be built.
    """
    step = worker_state.step
    try:
        if is_operator_step(step):
            # operator step: its code is generated, so no agent reads the
            # setup cells' outputs and they are not run at build time
            notebook_path = build_step_notebook(
                step,
                worker_state.dataset_profile,
                worker_state.sources_metadata,
                run_setup_cells=False,
                user_id=worker_state.user_id,
                run_id=worker_state.run_id,
            )
            # the operator cells: a short task cell, the Operator parameters
            # and the locked calls of the operator functions
            insert_operator_cells(notebook_path, step)
            target_node = 'operator_executor'
        else:
            # engineer step: the setup cells run now, so the agent can
            # read the data preview, profile and null report
            notebook_path = build_step_notebook(
                step,
                worker_state.dataset_profile,
                worker_state.sources_metadata,
                run_setup_cells=True,
                user_id=worker_state.user_id,
                run_id=worker_state.run_id,
            )
            insert_task_cell(notebook_path, step)
            # the seed cell is the empty code cell after the task cell
            # where the agent starts writing its code
            insert_seed_code_cell(notebook_path)
            target_node = 'engineer'
    # the notebook could not be built, e.g. a source file is unreadable:
    # the step fails with the reason and goes back to the dispatcher
    # (the graph task's time limit ends the run instead)
    except SoftTimeLimitExceeded:
        raise
    except Exception as build_error:
        log.exception(
            '📓 [notebook_scaffolder] step=%r notebook could not be built',
            step.step_id,
        )
        return Command(
            goto='step_dispatcher',
            update={
                'step_statuses': [
                    StepStatus(
                        step_id=step.step_id,
                        status='failed',
                        error_details=(
                            f'the notebook could not be built: {build_error}'
                        ),
                    )
                ],
            },
        )

    # an operator notebook is complete and runs as is; an engineer
    # notebook is ready for the agent's code
    log.info(
        '📓 [notebook_scaffolder] step=%r built %r → %s',
        step.step_id,
        notebook_path,
        target_node,
    )
    return Command(
        goto=Send(
            target_node,
            worker_state.model_copy(update={'notebook_uri': notebook_path}),
        )
    )
