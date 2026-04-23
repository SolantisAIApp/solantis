from typing import Optional

from solantis_mvp.helpers.file_storage import (
    download_target_dataset_to_tmp_parquet,
)
from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.graph.full_dataset_graph.stream_graph import (
    stream_full_dataset_graph,
)
from solantis_mvp.worker.schemas.run_results import SampleRunResult
from solantis_mvp.worker.schemas.state import FullDatasetGraphState


@celery_app.task(name='run_full_dataset_imputation')
def run_full_dataset_imputation(
    sample_result: dict,
    confidence_threshold: Optional[float] = None,
) -> dict:
    """Celery task: run the full-dataset graph on an approved sample run.

    Args:
        sample_result: SampleRunResult.model_dump() from the prior sample
            run; supplied by the FastAPI approval endpoint.
        confidence_threshold: Optional user-supplied threshold passed
            through to FullDatasetGraphState. Not consumed yet.

    Returns:
        Serialized stream_full_dataset_graph output — a dict with
        final_response (FullRunResult dict) and run_id. Celery writes
        this return value to the Redis result backend automatically.
    """
    sample_run = SampleRunResult.model_validate(sample_result)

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
        source_uris=sample_run.source_uris or [],
        sources_metadata=sample_run.sources_metadata or [],
        sample_plan=sample_run.plan,
        sample_notebooks=sample_run.step_notebooks,
        marker_classification=sample_run.marker_classification,
        confidence_threshold=confidence_threshold,
    )

    return stream_full_dataset_graph(graph_state)
