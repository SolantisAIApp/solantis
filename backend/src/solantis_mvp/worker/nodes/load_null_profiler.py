import logging
from pathlib import Path
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
import polars as pl
from celery.exceptions import SoftTimeLimitExceeded
from pydantic import ValidationError

from solantis_mvp.helpers.file_storage import (
    download_target_dataset_to_tmp_parquet,
    generate_run_tmp_path,
)
from solantis_mvp.helpers.sanitize import generate_handle
from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.exceptions import DataWriteError
from solantis_mvp.worker.helpers.cost_and_runtime import measure_node_runtime
from solantis_mvp.worker.helpers.missing_value_report import (
    build_null_report,
)
from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    GraphError,
    SourceMetadata,
)

log = logging.getLogger('solantis.graph')


@measure_node_runtime('load_null_profiler')
def load_null_profiler(state: FillGraphState) -> dict:
    """LangGraph node:
    Downloads target and sources to /tmp, profiles nulls in target,
    returns metadata for all datasets.
    """
    user_id = state.input_state.user_id
    target_uri = state.input_state.target_uri
    source_uris = state.input_state.source_uris
    run_id = state.input_state.run_id

    # download and convert target dataset to parquet
    tmp_path = download_target_dataset_to_tmp_parquet(
        user_id=user_id,
        run_id=run_id,
        s3_uri=target_uri,
    )

    # S3 client for source downloads
    s3 = boto3.client('s3')

    # download and process user-supplied sources
    sources_metadata = []  # list of dictionaries with metadata for each source
    # handles already given out, to keep two sources from sharing one
    taken_handles: set[str] = set()

    for idx, source_uri in enumerate(source_uris):
        # Parse S3 URI for each of the source URIs
        parsed = urlparse(source_uri)  # break string into url components
        src_bucket = parsed.netloc  # first part is the bucket
        src_key = parsed.path.lstrip('/')  # second part is the key
        src_ext = Path(src_key).suffix.lower()  # third part is the extension

        # generate source_handle from original S3 key for LLM context
        file_stem = generate_handle(src_key)
        # generate_handle drops the extension, so files sharing a stem
        # collide. append the extension to keep the handles distinct
        source_handle = file_stem
        if source_handle in taken_handles:
            source_handle = f'{file_stem}_{src_ext.lstrip(".")}'
        taken_handles.add(source_handle)

        # the source's file in the run folder, named by its handle, which is
        # unique within the run, e.g. source/companies.csv
        src_tmp_path = generate_run_tmp_path(
            user_id=user_id,
            run_id=run_id,
            folder='source',
            file_name=f'{source_handle}{src_ext}',
        )

        try:
            # download source file from S3 to tmp path
            s3.download_file(src_bucket, src_key, str(src_tmp_path))

            # add source to sources_metadata with uri and source_handle
            sources_metadata.append(
                SourceMetadata(
                    uri=str(src_tmp_path),
                    s3_uri=source_uri,
                    source_handle=source_handle,
                    # recover original filename: handle already strips
                    # timestamp and run_id suffix appended by upload_raw_to_s3
                    original_filename=file_stem + src_ext,
                    file_type=src_ext.lstrip('.'),
                )
            )
        # the graph task's time limit ends the run as stopped, not as a failure
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            raise DataWriteError(
                f'Error loading source {idx} from S3: {e}'
            ) from e

    # Add target dataset itself as a source with handle "target_internal"
    # This allows the LLM to reference values filled from the target dataset
    target_ext = Path(urlparse(target_uri).path).suffix.lower()
    sources_metadata.append(
        SourceMetadata(
            uri=str(tmp_path),
            s3_uri=target_uri,
            source_handle=TARGET_INTERNAL_HANDLE,
            original_filename='target',
            file_type=target_ext.lstrip('.'),
        )
    )

    try:
        report = build_null_report(pl.scan_parquet(tmp_path))
    except ValidationError as e:
        raise DataWriteError(f'Error creating missing value report: {e}') from e

    # a dataset with no missing values has nothing to fill, so the run
    # goes straight to graph_output_handler with the error for the user
    if report.null_count == 0:
        log.warning(
            '🕳️ [load_null_profiler] ❌ the dataset has no missing values'
        )
        return {
            'local_raw_dataset_uri': str(tmp_path),
            'missing_value_report': report,
            'sources_metadata': sources_metadata,
            # graph_output_handler builds the result with the run's ids
            'run_id': run_id,
            'user_id': user_id,
            'error': GraphError(
                error_type='input_failure',
                source_node='load_null_profiler',
                reason=(
                    'Your dataset has no empty cells to fill. Upload a dataset '
                    'with missing values.'
                ),
            ),
        }

    return {
        'local_raw_dataset_uri': str(tmp_path),
        'missing_value_report': report,
        'sources_metadata': sources_metadata,
    }
