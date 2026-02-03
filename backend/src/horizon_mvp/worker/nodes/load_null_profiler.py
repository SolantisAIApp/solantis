from pathlib import Path
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
import polars as pl
from langgraph.runtime import Runtime
from pydantic import ValidationError

from horizon_mvp.helpers.sanitize import generate_handle
from horizon_mvp.worker.exceptions import DataWriteError
from horizon_mvp.worker.helpers.missing_value_report import (
    create_missing_value_report,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import (
    GraphState,
    RawState,
    SourceMetadata,
)


def load_null_profiler(
    state: GraphState, *, runtime: Runtime[ContextSchema]
) -> dict:
    """LangGraph node:
    Downloads target and sources to /tmp, adds horizon_id to target,
    profiles nulls in target, returns metadata for all datasets.
    """
    user_id = state.input_state.user_id
    target_uri = state.input_state.target_uri
    source_uris = state.input_state.source_uris
    run_id = state.input_state.run_id

    # split the S3 uri from state into parts scheme, bucket, and key
    parsed_target_uri = urlparse(target_uri)
    bucket = parsed_target_uri.netloc
    key = parsed_target_uri.path.lstrip('/')
    ext = Path(key).suffix.lower()

    # generate standardized tmp path for target file
    tmp_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='load_null_profiler',
        step_name='download_raw',
        ext='parquet',
    )
    Path(tmp_path).parent.mkdir(parents=True, exist_ok=True)

    # temp directory for intermediate files during download/conversion
    tmp_dir = Path('/tmp/horizon_mvp')

    # initialize S3 client
    s3 = boto3.client('s3')

    # download and process target dataset
    try:
        if ext == '.parquet':
            # download parquet file directly from S3
            s3.download_file(bucket, key, str(tmp_path))
        else:
            # download CSV to temp location, then convert to Parquet
            csv_tmp = tmp_dir / f'{run_id}_temp.csv'
            s3.download_file(bucket, key, str(csv_tmp))
            pl.read_csv(csv_tmp).write_parquet(tmp_path)
            csv_tmp.unlink()  # clean up temp CSV
        # add a horizon id column as stable row identifier
        df = pl.read_parquet(tmp_path)

        if 'horizon_id' not in df.columns:
            # add a horizon_id column, keep it simple for now, simple index is
            # also easier to understand by an LLM, make a more unique id later
            # but only if needed
            df = df.with_columns(pl.arange(0, df.height).alias('horizon_id'))
            # overwrite with horizon_id added
            write_dataframe_to_tmp(df, tmp_path, format='parquet')
    except Exception as e:
        # surface the original error in custom error, this will stop the graph
        # execution
        raise DataWriteError(f'Error writing target file to /tmp: {e}') from e

    # download and process user-supplied sources
    sources_metadata = []  # list of dictionaries with metadata for each source

    for idx, source_uri in enumerate(source_uris):
        # Parse S3 URI for each of the source URIs
        parsed = urlparse(source_uri)  # break string into url components
        src_bucket = parsed.netloc  # first part is the bucket
        src_key = parsed.path.lstrip('/')  # second part is the key
        src_ext = Path(src_key).suffix.lower()  # third part is the extension

        # generate standardized tmp path for source file
        src_tmp_path = generate_tmp_path(
            user_id=user_id,
            run_id=run_id,
            file_type='source',
            node_name='load_null_profiler',
            step_name='download_source',
            ext=src_ext.lstrip('.'),
        )
        Path(src_tmp_path).parent.mkdir(parents=True, exist_ok=True)

        try:
            # download source file from S3 to tmp path
            s3.download_file(src_bucket, src_key, str(src_tmp_path))

            # generate source_handle from original S3 key for LLM context
            source_handle = generate_handle(src_key)

            # add source to sources_metadata with uri and source_handle
            sources_metadata.append(
                SourceMetadata(
                    uri=str(src_tmp_path), source_handle=source_handle
                )
            )
        except Exception as e:
            raise DataWriteError(
                f'Error loading source {idx} from S3: {e}'
            ) from e

    # Add target dataset itself as a source with handle "target"
    # This allows the LLM to reference values imputed from the target dataset
    sources_metadata.append(
        SourceMetadata(uri=str(tmp_path), source_handle='target')
    )

    # Define null markers, passed in at runtime
    marker_list = runtime.context.missing_value_markers

    # Add blanks to the list of string markers from config

    try:
        # Create missing value report, excludes horizon_id column by default
        report = create_missing_value_report(Path(tmp_path), marker_list)
    except ValidationError as e:
        raise DataWriteError(f'Error creating missing value report: {e}') from e

    # build RawState and validate
    try:
        new_raw_state = RawState(
            local_target_uri=str(tmp_path),  # write data uri to state
            missing_value_report=report,  # write report to state
            sources_metadata=sources_metadata,  # write sources metadata to state # noqa: E501
        )
    except ValidationError as e:
        raise DataWriteError(f'Invalid RawState: {e}') from e

    return {'raw_state': new_raw_state}
