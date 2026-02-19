import json
from pathlib import Path

import polars as pl

from horizon_mvp.config import settings as app_settings
from horizon_mvp.helpers.file_storage import upload_to_s3
from horizon_mvp.worker.helpers.output_data import (
    build_preview_data,
    build_run_stats,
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
from horizon_mvp.worker.schemas.state import FinalResponse, GraphState

# TODO: DEV ONLY — Set to False before production.
# When True, falls back to text_summary_md from a previous run
# if the current run has no text_output (planner was skipped).
REUSE_PLANNER_OUTPUT = False


def graph_output_handler(state: GraphState) -> dict:
    """Build the final graph response for the API."""
    # type guards: both are Optional on GraphState but guaranteed
    # to exist by the time this node runs — load_null_profiler sets
    # raw_state, planner sets workflow_state, and all graph edges
    # between them are unconditional
    assert state.workflow_state is not None
    assert state.raw_state is not None

    # TODO: currently passes through on the first planner failure.
    # Future: evaluator retries the planner up to max attempts,
    # then routes here once retries are exhausted — this node
    # should still handle the final error response for the API.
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
    upload_to_s3(
        local_path=preview_json_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # --- format and store text summary markdown ---
    raw_text = state.workflow_state.text_output
    text_summary_md = format_text_summary_md(raw_text)
    # TODO: DEV ONLY start — remove when REUSE_PLANNER_OUTPUT is removed
    if not text_summary_md and REUSE_PLANNER_OUTPUT:
        text_summary_md = state.workflow_state.final_response.text_summary_md
    # TODO: DEV ONLY end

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
        upload_to_s3(
            local_path=summary_path,
            bucket=app_settings.aws_data_bucket,
            region=app_settings.aws_region,
            folder='outputs',
        )

    # --- compute and store run stats ---
    run_stats = build_run_stats(
        full_df=full_df,
        target_uri=state.input_state.target_uri,
        sources_metadata=state.raw_state.sources_metadata,
    )
    run_stats_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='run_stats',
        ext='json',
    )
    Path(run_stats_path).parent.mkdir(parents=True, exist_ok=True)
    Path(run_stats_path).write_text(json.dumps(run_stats))
    upload_to_s3(
        local_path=run_stats_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # --- persist raw planner JSON output to S3 for analysis ---
    json_output = state.workflow_state.json_output
    if json_output:
        json_output_path = generate_tmp_path(
            user_id=user_id,
            run_id=run_id,
            file_type='target',
            node_name='graph_output_handler',
            step_name='planner_json_output',
            ext='json',
        )
        Path(json_output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(json_output_path).write_text(json.dumps(json_output))
        upload_to_s3(
            local_path=json_output_path,
            bucket=app_settings.aws_data_bucket,
            region=app_settings.aws_region,
            folder='intermediary',
            max_retries=1,
        )

    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'final_response': FinalResponse(
                result_dataset_parquet_uri=result_parquet_s3_uri,
                result_dataset_csv_uri=result_csv_s3_uri,
                preview=preview_dict,
                text_summary_md=text_summary_md,
                run_stats=run_stats,
            ),
        },
    )

    return {'workflow_state': updated_workflow_state}
