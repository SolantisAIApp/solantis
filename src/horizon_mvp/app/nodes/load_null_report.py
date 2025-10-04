from pathlib import Path
from urllib.parse import urlparse

import gcsfs  # type: ignore[import-untyped]
import polars as pl
from langgraph.runtime import Runtime
from pydantic import ValidationError

from horizon_mvp.app.exceptions import DataWriteError
from horizon_mvp.app.helpers.missing_value_report import (
    create_missing_value_report,
)
from horizon_mvp.app.schemas.state import (
    ContextSchema,
    OverallState,
    RawState,
)


def load_null_report(
    state: OverallState, *, runtime: Runtime[ContextSchema]
) -> dict:
    """
    LangGraph node: copy GCS file and create MissingValueReport,
    write both to RawState
    """
    source_uri = state.input_state.source_uri
    run_id = state.input_state.run_id
    fs = gcsfs.GCSFileSystem(
        # use the environment variable to get token from Google Cloud
        token='google_default'
    )
    ext = Path(urlparse(source_uri).path).suffix.lower()

    # create /tmp/horizon_mvp directory if it doesn't exist
    tmp_dir = Path('/tmp/horizon_mvp')
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # create per app tmp directory
    tmp_path = Path('/tmp/horizon_mvp') / f'{run_id}.parquet'

    try:
        if ext == '.parquet':
            fs.get(source_uri, str(tmp_path))
        else:
            # read CSV and write Parquet
            pl.read_csv(source_uri).write_parquet(tmp_path)
    except Exception as e:
        # surface the original error in custom error
        raise DataWriteError(f'Error writing source file to /tmp: {e}') from e

    # Define null markers, passed in at runtime
    marker_list = runtime.context.missing_value_markers

    # Add blanks to the list of string markers from config

    try:
        # Create missing value report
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

    return {'raw_state': new_raw_state.model_dump()}
