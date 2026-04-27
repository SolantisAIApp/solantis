import json
import logging
from pathlib import Path
from typing import Union

import polars as pl

from solantis_mvp.helpers.file_storage import (
    generate_tmp_path,
    upload_to_s3,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.output_data import (
    build_preview_data,
    build_run_stats,
    build_text_summary_md,
    drop_horizon_cols,
    sample_to_preview,
    validate_imputation_quality,
)
from solantis_mvp.worker.schemas.imputation_plan import (
    FullDatasetImputationPlan,
    SampleImputationPlan,
)
from solantis_mvp.worker.schemas.run_results import (
    FullRunResult,
    SampleRunResult,
)
from solantis_mvp.worker.schemas.state import (
    FullDatasetGraphState,
    SampleGraphState,
)

log = logging.getLogger('horizon.graph')

# deterministic mapping from internal error types to user-facing
# messages — keeps technical details out of the UI
_ERROR_MESSAGES = {
    'planning_failure': ("We couldn't create a suitable imputation plan."),
    'template_failure': ('Issue preparing the imputation steps.'),
    'code_failure': ("The imputation code couldn't be completed."),
    'timeout': 'The operation timed out.',
    'runtime_error': 'An unexpected error occurred.',
}


def graph_output_handler(
    state: Union[SampleGraphState, FullDatasetGraphState],
) -> dict:
    """Build the final graph response for the API.

    Args:
        state: Shared parent state (SampleGraphState or
            FullDatasetGraphState).

    Returns:
        {'final_response': SampleRunResult | FullRunResult}
    """
    is_sample = isinstance(state, SampleGraphState)

    # error path — check before any assertions since
    # scoring_result won't be set on error
    if state.error is not None:
        user_message = _ERROR_MESSAGES.get(
            state.error.error_type,
            'An unexpected error occurred.',
        )
        error_detail = f'{user_message} (error: {state.error.reason})'
        errors = [{'message': error_detail}]
        # the sample and full graphs return different run-result types,
        # so construct the one matching the graph this node runs in
        final_response: SampleRunResult | FullRunResult
        if is_sample:
            final_response = SampleRunResult(
                errors=errors,
                run_id=state.run_id,
                user_id=state.user_id,
            )
        else:
            final_response = FullRunResult(
                errors=errors,
                run_id=state.run_id,
                user_id=state.user_id,
            )
        return {'final_response': final_response}

    # TODO(#359): full-mode dev short-circuit — engineer nodes aren't wired
    # in full mode yet, so the subgraph ends after plan_reviewer with no
    # scoring_result. Return the plan via FullRunResult.debug_plan so it
    # can be inspected. Remove this branch when engineer nodes land.
    if not is_sample and state.scoring_result is None:
        return {
            'final_response': FullRunResult(
                run_id=state.run_id,
                user_id=state.user_id,
                debug_plan=state.plan
                if isinstance(state.plan, FullDatasetImputationPlan)
                else None,
            ),
        }

    # success path — type guards
    if state.scoring_result is None:
        raise ValueError(
            'scoring_result is not set — confidence_scorer must '
            'run before graph_output_handler'
        )
    if state.user_id is None or state.run_id is None:
        raise ValueError('user_id and run_id required for graph_output_handler')
    if state.local_raw_dataset_uri is None:
        raise ValueError(
            'local_raw_dataset_uri required for graph_output_handler '
            '(set by load_null_profiler in sample graph, by the Celery '
            'task in the full-dataset graph)'
        )

    user_id = state.user_id
    run_id = state.run_id
    sources_metadata = state.sources_metadata or []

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
        for src in sources_metadata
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
        sources_metadata=sources_metadata,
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
    raw_schema = pl.read_parquet_schema(state.local_raw_dataset_uri)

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
            # If a cast fails, throw an error, the user needs to
            # receive the dataset with the same schema as the raw
            # upload.
            pl.col(col).cast(raw_dtype, strict=True),
        )

    # write the cleaned result dataset to tmp as Parquet,
    # then upload to S3
    clean_result_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='parquet',
    )
    write_dataframe_to_tmp(
        clean_df,
        clean_result_path,
        format='parquet',
    )
    imputed_parquet_uri = upload_to_s3(
        local_path=clean_result_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
        graph_mode=state.graph_mode,
    )

    # write the cleaned result dataset to tmp as CSV,
    # then upload to S3
    clean_csv_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_output_handler',
        step_name='result_dataset',
        ext='csv',
    )
    write_dataframe_to_tmp(clean_df, clean_csv_path, format='csv')
    imputed_csv_uri = upload_to_s3(
        local_path=clean_csv_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
        graph_mode=state.graph_mode,
    )

    # Generate and store preview JSON for UI dataset preview
    # from sampled data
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
        graph_mode=state.graph_mode,
    )

    # Build text summary markdown for UI — three parts:
    # dataset understanding, LLM step summary, run stats sentence
    text_summary_md = build_text_summary_md(
        plan=state.plan,
        run_stats=run_stats,
    )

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
            graph_mode=state.graph_mode,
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
        graph_mode=state.graph_mode,
    )

    # sample-specific: collect step notebook URIs + map local source
    # URIs to s3:// for portable handoff to the full-dataset graph
    if is_sample:
        step_notebooks = {
            status.step_id: status.notebook_uri
            for status in state.step_statuses
            if status.status == 'completed' and status.notebook_uri
        }
        sources_with_s3_uris = None
        if sources_metadata:
            sources_with_s3_uris = [
                src.model_copy(update={'uri': src.s3_uri})
                for src in sources_metadata
                if src.s3_uri is not None
            ]
        assert isinstance(state, SampleGraphState)
        assert state.raw_state is not None
        # narrow PlanUnion → SampleImputationPlan; sample mode only
        # ever produces sample plans
        assert state.plan is None or isinstance(
            state.plan, SampleImputationPlan
        )
        return {
            'final_response': SampleRunResult(
                preview=preview_dict,
                text_summary_md=text_summary_md,
                run_stats=run_stats,
                run_id=run_id,
                user_id=user_id,
                plan=state.plan,
                step_notebooks=step_notebooks,
                full_dataset_uri=state.input_state.target_uri,
                sources_metadata=sources_with_s3_uris,
                marker_classification=state.raw_state.marker_classification,
            ),
        }

    return {
        'final_response': FullRunResult(
            preview=preview_dict,
            text_summary_md=text_summary_md,
            run_stats=run_stats,
            run_id=run_id,
            user_id=user_id,
            imputed_parquet_uri=imputed_parquet_uri,
            imputed_csv_uri=imputed_csv_uri,
        ),
    }
