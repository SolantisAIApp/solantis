"""Templating engineer node for the imputation core subgraph.

TODO: stub — this node immediately marks any dispatched step as
completed without doing any real work, so the step_dispatcher loop can
be exercised end-to-end. Replace with the real templating_engineer
node that generates a notebook template, together with the
coding_engineer and executor nodes that actually produce the step's
output dataset.
"""

import logging
from typing import TypedDict

from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('horizon.graph')


class TemplatingEngineerOutput(TypedDict):
    """Partial state update returned by the templating engineer node."""

    step_statuses: list[StepStatus]


def templating_engineer(
    worker_state: StepWorkerState,
) -> TemplatingEngineerOutput:
    """Mark the dispatched step as completed and return its status.

    TODO: stub — the real implementation will generate and iterate on
    a notebook template for the step, handing off to the
    coding_engineer and executor nodes which ultimately produce the
    step's output dataset. For now this stub simply echoes a completed
    StepStatus back so the dispatcher can advance to the next step.

    Args:
        worker_state: StepWorkerState delivered by the step dispatcher
            via Send, with the step's input_dataset_uri and
            output_dataset_uri already resolved.

    Returns:
        Dict updating state with a single completed StepStatus entry
        for this step, which the parent state reducer merges into the
        subgraph-level step_statuses list.
    """
    step = worker_state.step
    log.info(
        '🧩 [templating_engineer] stub received step %r — input=%s output=%s',
        step.step_id,
        step.input_dataset_uri,
        step.output_dataset_uri,
    )
    # TODO: replace the instant completion below with real templating
    # / coding / execution work that produces an actual parquet file
    # at output_dataset_uri before marking the step completed
    return {
        'step_statuses': [
            StepStatus(
                step_id=step.step_id,
                status='completed',
                output_dataset_uri=step.output_dataset_uri,
                attempts=1,
            )
        ]
    }
