import logging

import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.constants import (
    COL_COUNT_SAMPLING_THRESHOLD,
    # minimum number of cells in a dataset to trigger sampling
    SAMPLING_CELL_THRESHOLD,
    TEXT_HEAVY_AVG_STR_LENGTH,
    TEXT_HEAVY_STRING_COL_RATIO,
    WIDE_DATASET_COL_THRESHOLD,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    align_df_to_profile,
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import (
    DatasetProfile,
    GraphState,
    WorkflowState,
)

log = logging.getLogger('horizon.graph')


def _is_text_heavy(dataset_profile: DatasetProfile, n_cols: int) -> bool:
    """Check if the dataset has many long text fields.

    Args:
        dataset_profile: DatasetProfile
        n_cols: number of columns in the dataset

    Returns:
        True if the dataset has many long text fields, False otherwise
    """
    if n_cols == 0:
        return False
    string_cols = [
        meta
        for meta in dataset_profile.columns.values()
        if meta.get('kind') == 'string'
    ]
    if not string_cols:
        return False
    if len(string_cols) / n_cols < TEXT_HEAVY_STRING_COL_RATIO:
        return False
    avg_lengths = [
        meta['avg_length']
        for meta in string_cols
        if meta.get('avg_length') is not None
    ]
    if not avg_lengths:
        return False
    return (sum(avg_lengths) / len(avg_lengths)) > TEXT_HEAVY_AVG_STR_LENGTH


def sampler(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Prepare the target dataset for the planner prompt.

    Reads the local target file, adds a stable row identifier,
    applies sampling if the dataset exceeds size thresholds, aligns
    dtypes to the profile, and writes the result as parquet for
    downstream nodes.
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for sampler')
    raw_state = state.raw_state

    if raw_state.dataset_profile is None:
        raise ValueError('dataset_profile required for sampler')
    dataset_profile = raw_state.dataset_profile

    # load local target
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
        total_cells > SAMPLING_CELL_THRESHOLD
        or n_cols > COL_COUNT_SAMPLING_THRESHOLD
    )

    # wide: >= 40 cols; text_heavy: >= 25% string cols with avg length > 80
    is_wide = n_cols >= WIDE_DATASET_COL_THRESHOLD
    text_heavy = _is_text_heavy(dataset_profile, n_cols)
    # TODO: DEBUG ONLY — remove before production
    log.warning(
        f'🐛 [DEBUG][sampler] dataset classification: '
        f'{n_rows}x{n_cols} | '
        f'narrow/medium={not is_wide} wide={is_wide} '
        f'text_heavy={text_heavy}'
    )
    # TODO: DEBUG ONLY END

    if needs_sampling:
        # TODO: Add sampling logic — select a
        # subset of rows representative of missingness patterns based on the
        # dataset profile. For now, pass the full dataset through.
        log.info(
            f'Dataset exceeds sampling thresholds '
            f'({n_rows}x{n_cols}={total_cells} cells, '
            f'max={SAMPLING_CELL_THRESHOLD} cells / '
            f'{COL_COUNT_SAMPLING_THRESHOLD} cols) — sampling not '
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

    return {
        'workflow_state': WorkflowState(
            working_target_uri=str(aligned_path),
        ),
    }
