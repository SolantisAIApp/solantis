from pathlib import Path
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
import polars as pl
from langgraph.runtime import Runtime
from pydantic import ValidationError

from horizon_mvp.app.exceptions import DataWriteError
from horizon_mvp.app.helpers.missing_value_report import (
    create_missing_value_report,
)
from horizon_mvp.app.schemas.context import ContextSchema
from horizon_mvp.app.schemas.state import (
    GraphState,
    RawState,
)


def load_null_report(
    state: GraphState, *, runtime: Runtime[ContextSchema]
) -> dict:
    """
    LangGraph node: read S3 file and create MissingValueReport,
    write both to RawState
    """
    target_uri = state.input_state.target_uri
    run_id = state.input_state.run_id

    # split the S3 uri from state into parts scheme, bucket, and key
    parsed_target_uri = urlparse(target_uri)
    bucket = parsed_target_uri.netloc
    key = parsed_target_uri.path.lstrip('/')
    ext = Path(key).suffix.lower()

    # create /tmp/horizon_mvp directory if it doesn't exist
    tmp_dir = Path('/tmp/horizon_mvp')
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # create per app tmp directory
    tmp_path = Path('/tmp/horizon_mvp') / f'{run_id}.parquet'

    # initialize S3 client
    s3 = boto3.client('s3')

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
            df.write_parquet(tmp_path)  # overwrite with horizon_id added
    except Exception as e:
        # surface the original error in custom error
        raise DataWriteError(f'Error writing target file to /tmp: {e}') from e

    # Define null markers, passed in at runtime
    marker_list = runtime.context.missing_value_markers

    # Add blanks to the list of string markers from config

    try:
        # Create missing value report, excludes horizon_id column by default
        report = create_missing_value_report(tmp_path, marker_list)
    except ValidationError as e:
        raise DataWriteError(f'Error creating missing value report: {e}') from e

    # build RawState and validate
    try:
        new_raw_state = RawState(
            tmp_parquet_path=str(tmp_path),  # write data uri to state
            missing_value_report=report,  # write report to state
        )
    except ValidationError as e:
        raise DataWriteError(f'Invalid RawState: {e}') from e

    return {'raw_state': new_raw_state}
