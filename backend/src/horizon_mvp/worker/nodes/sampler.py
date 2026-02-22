import logging
from pathlib import Path

import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.constants import (
    SAMPLER_MAX_CELL_COUNT,
    SAMPLER_MAX_COL_COUNT,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    align_df_to_profile,
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState

log = logging.getLogger('horizon.graph')


def sampler(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Prepare the target dataset for the planner prompt.

    Reads the local target file, adds a stable row identifier,
    applies sampling if the dataset exceeds size thresholds, aligns
    dtypes to the profile, and writes the result as parquet for
    downstream nodes.
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for sampler')
    if state.raw_state.dataset_profile is None:
        raise ValueError('dataset_profile required for sampler')

    raw_state = state.raw_state
    dataset_profile = raw_state.dataset_profile

    # load local target
    target_ext = Path(raw_state.local_target_uri).suffix.lower()
    if target_ext == '.csv':
        df = pl.read_csv(raw_state.local_target_uri)
    else:
        df = pl.read_parquet(raw_state.local_target_uri)

    # add horizon_id as stable row identifier for the pipeline
    if 'horizon_id' not in df.columns:
        df = df.with_columns(
            pl.arange(0, df.height).alias('horizon_id'),
        )

    # check if dataset exceeds sampling thresholds
    n_rows = df.height
    n_cols = df.width
    total_cells = n_rows * n_cols
    needs_sampling = (
        total_cells > SAMPLER_MAX_CELL_COUNT or n_cols > SAMPLER_MAX_COL_COUNT
    )

    if needs_sampling:
        # TODO: Add sampling logic — select a
        # subset of rows representative of missingness patterns based on the
        # dataset profile. For now, pass the full dataset through.
        log.info(
            f'Dataset exceeds sampling thresholds '
            f'({n_rows}x{n_cols}={total_cells} cells, '
            f'max={SAMPLER_MAX_CELL_COUNT} cells / '
            f'{SAMPLER_MAX_COL_COUNT} cols) — sampling not '
            f'yet implemented, passing full dataset'
        )

    # align dtypes to profile for downstream processing
    aligned_df = align_df_to_profile(df, dataset_profile)

    aligned_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='sampler',
        step_name='prepare_planner_input',
        ext='parquet',
    )
    write_dataframe_to_tmp(aligned_df, aligned_path, format='parquet')

    updated_workflow_state = state.workflow_state.model_copy(
        update={'working_target_uri': str(aligned_path)},
    )

    return {'workflow_state': updated_workflow_state}
