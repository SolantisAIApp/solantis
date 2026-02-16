import json
from pathlib import Path

import polars as pl

from horizon_mvp.config import settings as app_settings
from horizon_mvp.helpers.file_storage import upload_to_s3
from horizon_mvp.worker.helpers.preview_dataset import (
    build_preview_data,
    drop_horizon_cols,
    sample_to_preview,
)
from horizon_mvp.worker.helpers.text_formatting import (
    format_text_summary_md,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.state import GraphState

# TODO: DEV ONLY — Set to False before production.
# When True, falls back to text_summary_md from a previous run
# if the current run has no text_output (planner was skipped).
REUSE_PLANNER_OUTPUT = True


def graph_output_handler(state: GraphState) -> dict:
    """Build the final graph response for the API."""
    # type guard: workflow_state is Optional on GraphState but
    # guaranteed to exist by the time this node runs
    assert state.workflow_state is not None

    # planner sets working_target_uri to None when it encounters
    # an error upstream — no dataset to process, pass through
    # the error state unchanged so it reaches the API response
    if state.workflow_state.working_target_uri is None:
        return {'workflow_state': state.workflow_state}

    # get user_id and run_id to construct S3 paths
    user_id = state.input_state.user_id
    run_id = state.input_state.run_id

    # read the last node's output dataset from tmp (local path)
    full_df = pl.read_parquet(
        state.workflow_state.working_target_uri,
    )

    # --- create and store clean full dataset (no horizon metadata) ---
    clean_df = drop_horizon_cols(full_df)
    clean_result_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='parquet',
    )
    # write the cleaned result dataset to tmp, then upload to S3
    write_dataframe_to_tmp(
        clean_df,
        clean_result_path,
        format='parquet',
    )
    result_parquet_s3_uri = upload_to_s3(
        local_path=clean_result_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # --- create and store clean CSV dataset ---
    clean_csv_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='csv',
    )
    write_dataframe_to_tmp(clean_df, clean_csv_path, format='csv')
    result_csv_s3_uri = upload_to_s3(
        local_path=clean_csv_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # --- generate and store preview JSON from sampled data ---
    (sample_df, imputed_cell_mask, not_imputed_cell_mask, imputed_cells) = (
        build_preview_data(full_df)
    )
    preview_dict = sample_to_preview(
        sample_df,
        imputed_cell_mask,
        not_imputed_cell_mask,
        imputed_cells,
    )
    preview_json_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='preview',
        ext='json',
    )
    Path(preview_json_path).parent.mkdir(
        parents=True,
        exist_ok=True,
    )
    Path(preview_json_path).write_text(
        json.dumps(preview_dict),
    )
    preview_s3_uri = upload_to_s3(
        local_path=preview_json_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # --- format and store text summary markdown ---
    raw_text = state.workflow_state.final_response.text_output
    text_summary_md = format_text_summary_md(raw_text)
    # TODO: DEV ONLY start — remove when REUSE_PLANNER_OUTPUT is removed
    if not text_summary_md and REUSE_PLANNER_OUTPUT:
        text_summary_md = state.workflow_state.final_response.text_summary_md
    # TODO: DEV ONLY end
    text_summary_uri = None

    if text_summary_md:
        summary_path = generate_tmp_path(
            user_id=user_id,
            run_id=run_id,
            file_type='target',
            node_name='graph_output_handler',
            step_name='text_summary',
            ext='md',
        )
        Path(summary_path).parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        Path(summary_path).write_text(text_summary_md)
        text_summary_uri = upload_to_s3(
            local_path=summary_path,
            bucket=app_settings.aws_data_bucket,
            region=app_settings.aws_region,
            folder='outputs',
        )

    updated_final_response = state.workflow_state.final_response.model_copy(
        update={
            'result_dataset_parquet_uri': result_parquet_s3_uri,
            'result_dataset_csv_uri': result_csv_s3_uri,
            'preview_uri': preview_s3_uri,
            'text_summary_md': text_summary_md or None,
            'text_summary_uri': text_summary_uri,
        },
    )
    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'final_response': updated_final_response,
        },
    )

    return {'workflow_state': updated_workflow_state}
