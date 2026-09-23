import logging
from typing import Union

from solantis_mvp.helpers.file_storage import (
    generate_tmp_path,
    upload_to_s3,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.imputation_metadata import (
    add_confidence_to_imputed,
    build_imputation_metadata_dfs,
    build_signals_and_postprocess_struct,
    clear_zero_confidence_fills,
    count_zero_confidence_cells,
)
from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.helpers.sanitize import (
    json_safe_nested_primitives,
)
from solantis_mvp.worker.schemas.state import (
    FullDatasetGraphState,
    SampleGraphState,
    ScoringResult,
    UncommittedFills,
)

log = logging.getLogger('solantis.graph')


@measure_node_runtime('confidence_scorer')
def confidence_scorer(
    state: Union[SampleGraphState, FullDatasetGraphState],
) -> dict:
    # raise if required fields are missing
    if state.dataset_profile is None:
        raise ValueError('dataset_profile required for confidence_scorer')
    if state.imputed_dataset_uri is None:
        raise ValueError(
            'imputed_dataset_uri required for confidence_scorer '
            '(set by step_dispatcher on completion)'
        )
    if state.target_dataset_uri is None:
        raise ValueError(
            'target_dataset_uri required for confidence_scorer '
            '(set by sampler or full_run_bootstrapper)'
        )
    if state.user_id is None or state.run_id is None:
        raise ValueError('user_id and run_id required for confidence_scorer')
    if state.missing_value_report is None:
        raise ValueError(
            'missing_value_report required for confidence_scorer '
            '(set by sampler or full_run_bootstrapper)'
        )

    imputed_dataset_uri = state.imputed_dataset_uri
    dataset_profile = state.dataset_profile
    target_baseline_uri = state.target_dataset_uri

    # build imputation metadata: all imputed cells with
    # source provenance
    imputation_metadata_df = build_imputation_metadata_dfs(
        target_recovered_path=imputed_dataset_uri,
        target_baseline_uri=target_baseline_uri,
        target_profile=dataset_profile,
        # defines which cells were allowed to be filled
        report=state.missing_value_report,
    )
    # detect imputation quality signals in imputed df
    signals_struct, postprocess_struct = build_signals_and_postprocess_struct(
        imputation_metadata_df=imputation_metadata_df,
        target_profile=dataset_profile,
        sources_metadata=state.sources_metadata or [],
        # TODO: pass again once the source verification signal in
        # imputation_metadata.build_signals_and_postprocess_struct is
        # fully implemented
        # lookup_columns=build_lookup_columns(
        #     state.plan, state.sources_metadata or []
        # ),
    )

    # compute confidence scores and add `confidence_evidence`
    # col to imputed df
    imputed_df = add_confidence_to_imputed(
        signal_scores=signals_struct,
        recovered_file_path=imputed_dataset_uri,
    )

    # values that could not be verified against the source they name,
    # or that name no source at all, counted per column and reason.
    # step_id is None: this runs on the merged dataset and no longer
    # knows which step recovered the value
    cell_zero_confidence_counts = count_zero_confidence_cells(signals_struct)
    uncommitted_fills = [
        UncommittedFills(column=col, reason=reason, count=count)
        for (col, reason), count in cell_zero_confidence_counts.items()
    ]
    if uncommitted_fills:
        log.warning(
            '⚠️ [confidence_scorer] %d values scored zero confidence: %s',
            sum(entry.count for entry in uncommitted_fills),
            {
                f'{col}/{reason}': count
                for (col, reason), count in (
                    cell_zero_confidence_counts.items()
                )
            },
        )

    # empty the cells holding those values, so the dataset written below
    # carries only values a check vouches for
    imputed_df = clear_zero_confidence_fills(imputed_df)

    # build standardized tmp output path for scored dataset
    output_path = generate_tmp_path(
        user_id=state.user_id,
        run_id=state.run_id,
        file_type='target',
        node_name='confidence_scorer',
        step_name='add_confidence',
        ext='parquet',
    )

    # write scored df to the new path as parquet
    write_dataframe_to_tmp(imputed_df.lazy(), output_path, format='parquet')

    # Upload intermediary file to S3 for persistence
    upload_to_s3(
        local_path=str(output_path),
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        graph_mode=state.graph_mode,
        max_retries=1,  # No retry - intermediary is non-critical
    )

    return {
        'scoring_result': ScoringResult(
            scored_dataset_uri=str(output_path),
            postprocess=json_safe_nested_primitives(postprocess_struct),
        ),
        'uncommitted_fills': uncommitted_fills,
    }
