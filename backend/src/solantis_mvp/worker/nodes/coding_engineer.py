"""Coding engineer node: writes imputation code cells in the step notebook."""

import logging

from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('horizon.graph')


def coding_engineer(worker_state: StepWorkerState) -> dict:
    step = worker_state.step
    log.info(
        '🛠️  [coding_engineer] marking step=%r completed (MVP stub)',
        step.step_id,
    )
    # TODO: MVP stub — replace with the real agent that writes imputation
    # code cells into the step notebook, then routes to executor node for
    # notebook execution, which then marks the step as completed
    # currently returns the step as received from the templating engineer and
    # sets status to 'completed' so the step dispatcher can dispatch the next
    # step
    return {
        'step_statuses': [
            StepStatus(
                step_id=step.step_id,
                status='completed',
                output_dataset_uri=step.output_dataset_uri,
                notebook_uri=worker_state.notebook_uri,
                attempts=1,
            )
        ]
    }
