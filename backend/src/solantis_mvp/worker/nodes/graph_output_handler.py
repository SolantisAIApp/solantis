import json
import logging
from pathlib import Path

import polars as pl

from solantis_mvp.helpers.file_storage import (
    REUSE_DATASETS,  # TODO: DEBUG ONLY - Remove before production.
    dev_fetch_reuse_artifact,  # TODO: DEBUG ONLY - Remove before production.
    upload_to_s3,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.output_data import (
    build_preview_data,
    build_run_stats,
    drop_horizon_cols,
    sample_to_preview,
    validate_imputation_quality,
)
from solantis_mvp.worker.helpers.text_formatting import (
    format_text_summary_md,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.nodes.planner import (  # noqa: E501  TODO: DEBUG ONLY
    REUSE_PLANNER_DATASET,
    REUSE_PLANNER_OUTPUT,
)
from solantis_mvp.worker.schemas.state import (
    FinalResponse,
    GraphState,
)

log = logging.getLogger('horizon.graph')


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

    # revert semantic handles → original filenames in the provenance column
    # so the user sees the names of the files they uploaded, not the
    # LLM-generated internal names used during imputation.
    # updates the source column in the output dataframe in place.
    handle_revert_map = {
        src.semantic_handle: src.original_filename
        for src in state.raw_state.sources_metadata
        if src.semantic_handle is not None
    }
    if 'source' in full_df.columns and handle_revert_map:
        source_col = pl.col('source')
        for semantic, original in handle_revert_map.items():
            source_col = source_col.str.replace_all(
                semantic, original, literal=True
            )
        full_df = full_df.with_columns(source_col.alias('source'))

    # Compute run stats
    run_stats = build_run_stats(
        full_df=full_df,
        target_uri=state.input_state.target_uri,
        sources_metadata=state.raw_state.sources_metadata,
    )

    # Validate imputation quality
    # TODO: V0 — log issues and continue regardless. Future: conditional
    # edge uses retry object with rationale to route back to planner for
    # planner re-imputation.
    retry_result = validate_imputation_quality(
        run_stats=run_stats,
        postprocess=state.workflow_state.postprocess,
    )
    # Construct rationale string for planner retry prompt
    if retry_result is not None:
        log.error(
            '\n'
            + '=' * 72
            + '\n'
            + '  DATA QUALITY VALIDATION FAILED\n'
            + '=' * 72
            + '\n'
            + retry_result['rationale']
            + '\n'
            + '=' * 72,
        )
    else:
        log.info('Quality validation passed — no issues')

    # Remove horizon metadata columns from output dataset
    clean_df = drop_horizon_cols(full_df)

    # cast back to the user's original dtypes so the output schema
    # matches exactly what was uploaded. the pipeline works with
    # profile dtypes internally but the user expects their schema back.
    raw_schema = pl.read_parquet_schema(
        state.raw_state.local_target_uri,
    )

    # after dropping horizon cols, the output must have exactly the
    # same columns as the raw upload — if not throw and error
    raw_cols = set(raw_schema.keys())
    output_cols = set(clean_df.columns)
    missing = raw_cols - output_cols
    extra = output_cols - raw_cols
    if missing or extra:
        raise ValueError(
            f'Column mismatch between raw and output dataset: '
            f'missing={sorted(missing)}, extra={sorted(extra)}'
        )
    # Cast datatypes back to the user's original dtypes
    for col, raw_dtype in raw_schema.items():
        if clean_df.schema.get(col) == raw_dtype:
            continue
        clean_df = clean_df.with_columns(
            # If a cast fails, throw an error, the user needs to receive the
            # dataset with the same schema as the raw upload.
            pl.col(col).cast(raw_dtype, strict=True),
        )

    clean_result_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='parquet',
    )
    # write the cleaned result dataset to tmp as Parquet, then upload to S3
    write_dataframe_to_tmp(
        clean_df,
        clean_result_path,
        format='parquet',
    )
    _result_parquet_s3_uri = upload_to_s3(  # noqa: F841
        local_path=clean_result_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # write the cleaned result dataset to tmp as CSV, then upload to S3
    clean_csv_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='csv',
    )
    write_dataframe_to_tmp(clean_df, clean_csv_path, format='csv')
    _result_csv_s3_uri = upload_to_s3(  # noqa: F841
        local_path=clean_csv_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )

    # Generate and store preview JSON for UI dataset preview from sampled data
    sample_df, cell_meta = build_preview_data(full_df)
    preview_dict = sample_to_preview(sample_df, cell_meta)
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

    # Format and store text summary markdown for UI
    raw_text = state.workflow_state.text_output
    text_summary_md = format_text_summary_md(raw_text)
    # TODO: DEBUG ONLY - REMOVE BEFORE PROD start
    # returns the planner text output associated with the reused planner dataset
    if not text_summary_md and REUSE_PLANNER_OUTPUT:
        reuse_cfg = REUSE_DATASETS[REUSE_PLANNER_DATASET]
        if 'text' in reuse_cfg:
            text_path = dev_fetch_reuse_artifact(reuse_cfg['text'])
            text_summary_md = Path(text_path).read_text()
    # TODO: DEBUG ONLY - REMOVE BEFORE PROD end

    # Persist text summary markdown to S3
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

    # Persist run stats to S3 for analysis and debugging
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

    # Persist raw planner JSON output to S3 for analysis and debugging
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
    # TODO: This returns the sample to the user, must be replaced with the
    # full dataset after logic for second run with same plan on full dataset
    # is implemented.
    # Update workflow state with final response
    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'retry': retry_result,
            # TODO: For the sample run, dataset download URIs are omitted
            # The full dataset run will return presigned HTTPS URLs here.
            # For the sample review stage only the JSON preview is returned.
            'final_response': FinalResponse(
                preview=preview_dict,
                text_summary_md=text_summary_md,
                run_stats=run_stats,
            ),
        },
    )

    return {'workflow_state': updated_workflow_state}
