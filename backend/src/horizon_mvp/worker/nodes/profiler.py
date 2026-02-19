import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.helpers.dataset_profile import create_dataset_profile
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState, RawState

# TODO: Ensure this node defines actual missing values using the
# MissingValueReport from the last node; this includes some 'maybe nulls' which
# need to be handled in the profiler. If this is not done the MissingValueReport
# is misleading and has nulls that are not actually missing.
# should update the MissingValueReport with only actual missing values.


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

    updated_raw_state = raw_state.model_copy(
        update={'dataset_profile': dataset_profile}
    )

    return {'raw_state': updated_raw_state}
