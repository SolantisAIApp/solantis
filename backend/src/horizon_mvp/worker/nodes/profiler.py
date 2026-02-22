import logging
from pathlib import Path

import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.helpers.dataset_profile import create_dataset_profile
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState, RawState

log = logging.getLogger('horizon.graph')

# TODO: Ensure this node defines actual missing values using the
# MissingValueReport from the last node; this includes some 'maybe nulls' which
# need to be detected in the profiler (and handled in the sampler)
# if done here, should update the MissingValueReport with only actual missing
# values.

# TODO: Replace all confirmed missing value markers (from markers_used)
# with real nulls before writing the aligned parquet. Currently the
# planner LLM receives marker strings like "N/A" and must detect them
# itself — normalizing to nulls here gives the planner clean input. Markers can
# still be accessed through the MissingValueReport.


def profiler(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Build dataset profile from the local target file.

    Reads the locally downloaded target file into a DataFrame and computes a
    dataset profile using the missing-value markers recorded in the
    MissingValueReport. Only writes the profile to state — downstream
    DataFrame preparation is handled by the sampler node.
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for profiler')

    raw_state: RawState = state.raw_state
    markers_used = raw_state.missing_value_report.markers_used

    # load local target into memory for profiling
    target_ext = Path(raw_state.local_target_uri).suffix.lower()
    if target_ext == '.csv':
        df = pl.read_csv(raw_state.local_target_uri)
    else:
        df = pl.read_parquet(raw_state.local_target_uri)

    dataset_profile = create_dataset_profile(df, markers_used)

    updated_raw_state = raw_state.model_copy(
        update={'dataset_profile': dataset_profile},
    )

    return {'raw_state': updated_raw_state}
