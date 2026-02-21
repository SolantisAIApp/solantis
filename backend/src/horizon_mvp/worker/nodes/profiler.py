import logging

import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.helpers.dataset_profile import create_dataset_profile
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    align_df_to_profile,
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState, RawState

log = logging.getLogger('horizon.graph')

# TODO: Ensure this node defines actual missing values using the
# MissingValueReport from the last node; this includes some 'maybe nulls' which
# need to be handled in the profiler
# (or maybe later in the core workflow, since this requires reasoning?).
# if done here, should update the MissingValueReport with only actual missing
# values.

# TODO: Replace all confirmed missing value markers (from markers_used)
# with real nulls before writing the aligned parquet. Currently the
# planner LLM receives marker strings like "N/A" and must detect them
# itself — normalizing to nulls here gives the planner clean input. Markers can
# still be accessed through the MissingValueReport.


def profiler(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Build dataset profile from the local target parquet.

    Reads the locally downloaded target file into a DataFrame and computes a
    dataset profile using the missing-value markers recorded in the
    MissingValueReport.
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for profiler')

    raw_state: RawState = state.raw_state
    markers_used = raw_state.missing_value_report.markers_used

    # load local target into memory for profiling
    df = pl.read_parquet(raw_state.local_target_uri)

    dataset_profile = create_dataset_profile(df, markers_used)

    # add horizon_id as stable row identifier for the pipeline
    if 'horizon_id' not in df.columns:
        df = df.with_columns(
            pl.arange(0, df.height).alias('horizon_id'),
        )

    # cast raw df to profile dtypes for downstream processing —
    # the planner works with semantically correct types
    aligned_df = align_df_to_profile(df, dataset_profile)
    aligned_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='profiler',
        step_name='cast_dtypes',
        ext='parquet',
    )
    # Write dataframe with correct dtypes to tmp
    write_dataframe_to_tmp(aligned_df, aligned_path, format='parquet')

    updated_raw_state = raw_state.model_copy(
        update={'dataset_profile': dataset_profile},
    )
    updated_workflow_state = state.workflow_state.model_copy(
        update={'working_target_uri': str(aligned_path)},
    )

    return {
        'raw_state': updated_raw_state,
        'workflow_state': updated_workflow_state,
    }
