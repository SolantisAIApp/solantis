import logging
from pathlib import Path

import polars as pl

from solantis_mvp.helpers.file_storage import (
    generate_tmp_path,
    upload_to_s3,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.constants import (
    COL_COUNT_SAMPLING_THRESHOLD,
    # minimum number of cells in a dataset to trigger sampling
    SAMPLING_CELL_THRESHOLD,
    TEXT_HEAVY_AVG_STR_LENGTH,
    TEXT_HEAVY_STRING_COL_RATIO,
    WIDE_DATASET_COL_THRESHOLD,
    DatasetSizeCategory,  # type annotation
)
from solantis_mvp.worker.exceptions import DataWriteError
from solantis_mvp.worker.helpers.dataset_profile import create_dataset_profile
from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.helpers.missing_value_report import (
    build_null_report,
)
from solantis_mvp.worker.helpers.sampling import (
    create_json_sample,
    create_representative_sample,
    dataset_needs_sampling,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    align_dtypes_to_profile,
)
from solantis_mvp.worker.schemas.null_reports import (
    SampleMissingValueReport,
)
from solantis_mvp.worker.schemas.state import (
    DatasetProfile,
    SampleGraphState,
)

log = logging.getLogger('solantis.graph')


def _is_text_heavy(dataset_profile: DatasetProfile, n_cols: int) -> bool:
    """Check if the dataset has many long text fields.

    Uses :class:`DatasetProfile` ``kind`` ``string`` or ``categorical`` for
    the column share; mean length uses ``avg_length`` where present (strings).
    """
    if n_cols == 0:
        return False
    text_cols = [
        meta
        for meta in dataset_profile.columns.values()
        if meta.get('kind') in ('string', 'categorical')
    ]
    if not text_cols:
        return False
    if len(text_cols) / n_cols < TEXT_HEAVY_STRING_COL_RATIO:
        return False
    avg_lengths = [
        meta['avg_length']
        for meta in text_cols
        if meta.get('avg_length') is not None
    ]
    if not avg_lengths:
        return False
    return (sum(avg_lengths) / len(avg_lengths)) > TEXT_HEAVY_AVG_STR_LENGTH


@measure_node_runtime('sampler')
def sampler(state: SampleGraphState) -> dict:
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
    raw_dataset_profile = raw_state.dataset_profile

    # load local target
    df = pl.read_parquet(raw_state.local_target_uri)

    # add solantis_idx as stable row identifier for the pipeline
    if 'solantis_idx' not in df.columns:
        df = df.with_columns(
            pl.arange(0, df.height).alias('solantis_idx'),
        )

    # check if dataset exceeds sampling thresholds
    n_rows = df.height
    n_cols = df.width
    total_cells = n_rows * n_cols
    needs_sampling = (
        total_cells > SAMPLING_CELL_THRESHOLD
        or n_cols > COL_COUNT_SAMPLING_THRESHOLD
    )

    # wide: >= 40 cols; text_heavy: profile string/categorical share + avg_len
    is_wide = n_cols >= WIDE_DATASET_COL_THRESHOLD
    text_heavy = _is_text_heavy(raw_dataset_profile, n_cols)
    log.warning(
        f'📊 [sampler] dataset classification: '
        f'{n_rows}x{n_cols} | '
        f'narrow/medium={not is_wide} wide={is_wide} '
        f'text_heavy={text_heavy}'
    )

    # cast columns to their profiled dtypes, mainly dates and datetimes
    # that the CSV read left as strings; collected because sampling and
    # the JSON sample select rows by position
    aligned_df = align_dtypes_to_profile(
        df.lazy(),
        raw_dataset_profile,
    ).collect()

    if needs_sampling:
        needs_sampling = dataset_needs_sampling(n_rows, is_wide, text_heavy)

    if needs_sampling:
        aligned_df = create_representative_sample(
            aligned_df,
            raw_state.missing_value_report,
            raw_dataset_profile,
            is_wide=is_wide,
            text_heavy=text_heavy,
        )
        log.info(
            f'Sampled {aligned_df.height} rows from {n_rows} '
            f'({n_rows}x{n_cols}={total_cells} cells)'
        )
    else:
        log.info(
            f'Sampling skipped: {n_rows}x{n_cols} dataset is at or below '
            f'the minimum row threshold for its classification '
            f'(wide={is_wide} text_heavy={text_heavy})'
        )

    # classify dataset for json sample sizing (text_heavy takes priority)
    # set category value based on dataset classification, this drives the
    # number of rows to sample for the json sample
    category: DatasetSizeCategory = (
        'text_heavy' if text_heavy else 'wide' if is_wide else 'narrow_medium'
    )

    # build null report and dataset profile for the pre-processed target
    # dataset, these reports are in a LLM friendly format. the report is
    # sample-scoped: its spans index the sampled frame, not the full one
    sample_missing_value_report = SampleMissingValueReport(
        **build_null_report(aligned_df.lazy()).model_dump()
    )
    dataset_profile = create_dataset_profile(aligned_df.lazy())

    # build compact json sample from the (possibly sampled) aligned dataframe
    json_sample = create_json_sample(
        aligned_df,
        sample_missing_value_report,
        dataset_profile,
        category=category,
    )

    aligned_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='sampler',
        step_name='prepare_planner_input',
        ext='parquet',
    )
    write_dataframe_to_tmp(aligned_df.lazy(), aligned_path, format='parquet')

    aligned_s3_uri = upload_to_s3(
        local_path=aligned_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        graph_mode=state.graph_mode,
        max_retries=1,  # No retry - intermediary is non-critical
    )
    if aligned_s3_uri is None:
        raise DataWriteError(
            f'Failed to upload aligned sample parquet to S3: {aligned_path}'
        )

    # write and upload json sample alongside the parquet for inspection
    json_sample_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='sampler',
        step_name='json_sample',
        ext='json',
    )
    Path(json_sample_path).parent.mkdir(parents=True, exist_ok=True)
    Path(json_sample_path).write_text(json_sample)
    upload_to_s3(
        local_path=json_sample_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        graph_mode=state.graph_mode,
        max_retries=1,
    )

    aligned = str(aligned_path)
    return {
        # local parquet path for planner tools to read
        'target_dataset_uri': aligned,
        # s3:// URI of the same aligned sample, for the notebook worker
        'target_s3_uri': aligned_s3_uri,
        # initial value of the running base dataset for step merging
        'merged_dataset_uri': aligned_s3_uri,
        # propagated to PipelineBuilderState so the step dispatcher can
        # construct deterministic per-step output uris and pass
        # user_id/run_id to step workers for S3 namespacing
        'run_id': state.input_state.run_id,
        'user_id': state.input_state.user_id,
        # compact JSON rows for planner prompt context
        'sample_json': json_sample,
        # null summary of the sample, for planner prompt context
        'sample_missing_value_report': sample_missing_value_report,
        # null summary of the full dataset; the mask of what may be filled
        'missing_value_report': raw_state.missing_value_report,
        # dataset profile for planner prompt context
        'dataset_profile': dataset_profile,
        # enriched source metadata for planner source exploration tools
        'sources_metadata': raw_state.sources_metadata,
    }
