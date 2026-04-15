"""Coding engineer node: writes imputation code cells in the step notebook."""

import logging

# TODO: dev only — used by the MVP passthrough below. Remove with it.
import shutil

# TODO: END dev only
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
    # TODO: dev only — copy input parquet to output path so the next step's
    # templating_engineer has a file to read. Remove once executor lands.
    # pretents that the input URI from step 1 is it's output URI - this would
    # be written by the executor node once implemented
    shutil.copyfile(
        step.input_dataset_uri,  # type: ignore[arg-type,type-var]
        step.output_dataset_uri,  # type: ignore[arg-type]
    )
    # TODO: END dev only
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
