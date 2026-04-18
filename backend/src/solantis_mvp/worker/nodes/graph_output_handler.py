import json
import logging
from pathlib import Path

import polars as pl

from solantis_mvp.helpers.file_storage import upload_to_s3
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.output_data import (
    build_preview_data,
    build_run_stats,
    drop_horizon_cols,
    sample_to_preview,
    validate_imputation_quality,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.schemas.state import (
    FinalResponse,
    SampleGraphState,
)

log = logging.getLogger('horizon.graph')


def graph_output_handler(state: SampleGraphState) -> dict:
    """Build the final graph response for the API."""

    # type guards: both are Optional on SampleGraphState but guaranteed
    # to exist by the time this node runs — load_null_profiler sets
    # raw_state, confidence_scorer sets scoring_result, and all graph
    # edges between them are unconditional
    assert state.raw_state is not None
    if state.scoring_result is None:
        raise ValueError(
            'scoring_result is not set — confidence_scorer must '
            'run before graph_output_handler'
        )

    # get user_id and run_id to construct S3 paths
    user_id = state.input_state.user_id
    run_id = state.input_state.run_id

    # read the scored dataset from confidence_scorer output
    full_df = pl.read_parquet(
        state.scoring_result.scored_dataset_uri,
    )

    # revert semantic handles → original filenames in the provenance
    # field so the user sees the names of the files they uploaded,
    # not the LLM-generated internal names used during imputation.
    # source is List(Struct({column, provenance})) — each row may
    # have multiple entries so we map over every struct in the list.
    handle_revert_map = {
        src.semantic_handle: src.original_filename
        for src in state.raw_state.sources_metadata
        if src.semantic_handle is not None
    }
    if 'source' in full_df.columns and handle_revert_map:
        # build a replacement expression for the provenance field
        # by chaining str.replace_all for each handle → filename
        reverted_provenance = pl.element().struct.field('provenance')
        for semantic, original in handle_revert_map.items():
            reverted_provenance = reverted_provenance.str.replace_all(
                semantic, original, literal=True
            )
        # apply the replacement to every struct in each row's list
        # using list.eval: rebuilds each struct with the original
        # column field unchanged and the provenance field replaced
        full_df = full_df.with_columns(
            pl.col('source')
            .list.eval(
                pl.struct(
                    pl.element().struct.field('column'),
                    reverted_provenance.alias('provenance'),
                )
            )
            .alias('source')
        )

    # Compute run stats
    run_stats = build_run_stats(
        full_df=full_df,
        target_uri=state.input_state.target_uri,
        sources_metadata=state.raw_state.sources_metadata,
    )

    # Validate imputation quality
    # TODO: use quality_issues to resolve fixable dataset issues
    # using the postprocess struct (dtype casts, incompatibilities)
    quality_issues = validate_imputation_quality(
        run_stats=run_stats,
        postprocess=state.scoring_result.postprocess,
    )
    if quality_issues is not None:
        log.error(
            '\n'
            + '=' * 72
            + '\n'
            + '  DATA QUALITY VALIDATION FAILED\n'
            + '=' * 72
            + '\n'
            + quality_issues['rationale']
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
    # TODO(#329): build text_summary_md from plan.data_understanding,
    # step summaries, and confidence stats
    text_summary_md = None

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

    return {
        'final_response': FinalResponse(
            preview=preview_dict,
            text_summary_md=text_summary_md,
            run_stats=run_stats,
        ),
    }
