import logging

import polars as pl

from solantis_mvp.helpers.file_storage import (
    generate_tmp_path,
    upload_to_s3,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.exceptions import DataWriteError
from solantis_mvp.worker.helpers.dataset_profile import create_dataset_profile
from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.helpers.missing_value_report import (
    build_null_report,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    align_dtypes_to_profile,
)
from solantis_mvp.worker.schemas.state import FullDatasetGraphState

log = logging.getLogger('solantis.graph')


@measure_node_runtime('full_run_bootstrapper')
def full_run_bootstrapper(state: FullDatasetGraphState) -> dict:
    """Preprocess the full-dataset target and produce subgraph metadata.

    Args:
        state: FullDatasetGraphState with local_raw_dataset_uri already
            populated by the Celery task.

    Returns:
        {target_dataset_uri, target_s3_uri, dataset_profile,
        missing_value_report}
    """
    if state.local_raw_dataset_uri is None:
        raise ValueError(
            'local_raw_dataset_uri required for full_run_bootstrapper'
        )
    if state.user_id is None or state.run_id is None:
        raise ValueError(
            'user_id and run_id required for full_run_bootstrapper'
        )

    # read the raw user-uploaded target (downloaded to /tmp by the
    # Celery task), with blanks already normalized to typed null there
    df = pl.read_parquet(state.local_raw_dataset_uri)

    # add solantis_idx as stable row identifier for the pipeline
    if 'solantis_idx' not in df.columns:
        df = df.with_columns(
            pl.arange(0, df.height).alias('solantis_idx'),
        )

    # infer logical dtypes so we know what to cast each column to (e.g.
    # a date column that the CSV read left as String).
    initial_profile = create_dataset_profile(df.lazy())

    # cast each column to its inferred profile dtype. matches the
    # preprocessed contract the sample graph produces in the sampler
    # node so the imputation core subgraph sees the same shape in both
    # modes.
    df = align_dtypes_to_profile(df.lazy(), initial_profile).collect()

    # rebuild profile + null report on the aligned df so they reflect
    # the final dtypes the imputation core subgraph will actually see.
    dataset_profile = create_dataset_profile(df.lazy())
    missing_value_report = build_null_report(df.lazy())

    aligned_path = generate_tmp_path(
        user_id=state.user_id,
        run_id=state.run_id,
        file_type='target',
        node_name='full_run_bootstrapper',
        step_name='prepare_target',
        ext='parquet',
    )
    write_dataframe_to_tmp(df.lazy(), aligned_path, format='parquet')

    # upload the nullified target parquet to S3 so the notebook worker
    # (out-of-process, no access to this worker's /tmp) can read it via
    # target_s3_uri when executing imputation step notebooks.
    aligned_s3_uri = upload_to_s3(
        local_path=aligned_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        graph_mode=state.graph_mode,
        max_retries=1,
    )
    if aligned_s3_uri is None:
        raise DataWriteError(
            f'Failed to upload aligned full parquet to S3: {aligned_path}'
        )

    # repoint target_internal.uri to this graph's local /tmp download —
    # the value carried over from the sample run still points at the
    # sample graph's tmp path
    updated_sources_metadata = [
        src.model_copy(update={'uri': state.local_raw_dataset_uri})
        if src.source_handle == 'target_internal'
        else src
        for src in (state.sources_metadata or [])
    ]

    # return the preprocessed target URIs + its metadata for the subgraph
    return {
        'target_dataset_uri': str(aligned_path),
        'target_s3_uri': aligned_s3_uri,
        # initial value of the running base dataset for step merging
        'merged_dataset_uri': aligned_s3_uri,
        'dataset_profile': dataset_profile,
        'missing_value_report': missing_value_report,
        'sources_metadata': updated_sources_metadata,
    }
