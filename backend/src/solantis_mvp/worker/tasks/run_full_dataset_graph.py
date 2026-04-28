import logging
from typing import Optional

from celery.result import AsyncResult
from pydantic import ValidationError

from solantis_mvp.helpers.file_storage import (
    download_target_dataset_to_tmp_parquet,
)
from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.graph.full_dataset_graph.stream_graph import (
    stream_full_dataset_graph,
)
from solantis_mvp.worker.helpers.run_errors import RUN_ERROR_MESSAGES
from solantis_mvp.worker.schemas.run_results import (
    FullRunResult,
    SampleRunResult,
)
from solantis_mvp.worker.schemas.state import FullDatasetGraphState

log = logging.getLogger('horizon.graph')


@celery_app.task(name='run_full_dataset_imputation')
def run_full_dataset_imputation(
    task_id: str,
    confidence_threshold: Optional[float] = None,
) -> dict:
    """Celery task: run the full-dataset graph on an approved sample run.

    Args:
        task_id: Celery task id of the prior sample run. The task fetches
            the sample's stored result from Redis and pulls all artifacts
            it needs (plan, notebooks, full_dataset_uri, marker
            classification) out of it.
        confidence_threshold: Optional user-supplied threshold passed
            through to FullDatasetGraphState.

    Returns:
        Serialized stream_full_dataset_graph output — a dict with
        final_response (FullRunResult dict) and run_id. Celery writes
        this return value to the Redis result backend automatically.

        On malformed sample input, returns a FullRunResult with `errors`
        populated (no exception raised) so the UI surfaces the problem
        through the standard polling response.
    """
    # fetch the sample run's stored result for this task id
    sample_payload = AsyncResult(task_id, app=celery_app).result

    try:
        # sample task wraps SampleRunResult under 'final_response'
        sample_run = SampleRunResult.model_validate(
            sample_payload['final_response']
        )
    except (ValidationError, KeyError, TypeError):
        log.exception(
            'Sample result for task_id=%s could not be parsed as '
            'SampleRunResult — returning structured error response',
            task_id,
        )
        # return a structured FullRunResult with errors populated so
        # the UI surfaces this through the standard polling response
        return {
            'final_response': FullRunResult(
                errors=[
                    {'message': RUN_ERROR_MESSAGES['sample_result_invalid']}
                ],
            ).model_dump(),
            'run_id': None,
        }

    if sample_run.run_id is None or sample_run.user_id is None:
        raise ValueError(
            'sample_result must carry run_id and user_id for the '
            'full-dataset run'
        )
    if sample_run.full_dataset_uri is None:
        raise ValueError(
            'sample_result.full_dataset_uri is required for the full run'
        )
    if sample_run.marker_classification is None:
        raise ValueError(
            'sample_result.marker_classification is required — the '
            'bootstrapper needs the LLM marker classification to '
            'nullify the raw dataset'
        )

    # download the raw target dataset to /tmp as parquet; the
    # bootstrapper reads it from this path at graph entry
    local_raw_dataset_uri = download_target_dataset_to_tmp_parquet(
        user_id=sample_run.user_id,
        run_id=sample_run.run_id,
        s3_uri=sample_run.full_dataset_uri,
    )

    graph_state = FullDatasetGraphState(
        run_id=sample_run.run_id,
        user_id=sample_run.user_id,
        local_raw_dataset_uri=local_raw_dataset_uri,
        sources_metadata=sample_run.sources_metadata or [],
        sample_plan=sample_run.plan,
        sample_notebooks=sample_run.step_notebooks,
        marker_classification=sample_run.marker_classification,
        confidence_threshold=confidence_threshold,
    )

    return stream_full_dataset_graph(graph_state)
