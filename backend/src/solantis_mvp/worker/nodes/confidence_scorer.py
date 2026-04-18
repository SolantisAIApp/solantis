from solantis_mvp.helpers.file_storage import upload_to_s3
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.imputation_metadata import (
    add_confidence_to_imputed,
    build_imputation_metadata_dfs,
    build_signals_and_postprocess_struct,
)
from solantis_mvp.worker.helpers.sanitize import (
    json_safe_nested_primitives,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.schemas.state import (
    SampleGraphState,
    ScoringResult,
)


def confidence_scorer(state: SampleGraphState) -> dict:
    # type guards: raw_state guaranteed by earlier nodes
    assert state.raw_state is not None

    # TODO: when adding full dataset graph support, branch here.
    # The dataset profile check below uses sample_dataset_profile;
    # in the full dataset graph this must use the full dataset
    # profile instead. The branch point is here — all guards and
    # the profile assignment should depend on which graph is running.

    # raise if required fields are missing
    if state.sample_dataset_profile is None:
        raise ValueError(
            'sample_dataset_profile required for confidence_scorer'
        )
    if state.imputed_dataset_uri is None:
        raise ValueError(
            'imputed_dataset_uri required for confidence_scorer '
            '(set by step_dispatcher on completion)'
        )
    if state.target_dataset_uri is None:
        raise ValueError(
            'target_dataset_uri required for confidence_scorer (set by sampler)'
        )

    imputed_dataset_uri = state.imputed_dataset_uri
    dataset_profile = state.sample_dataset_profile
    sampled_target_uri = state.target_dataset_uri

    # build imputation metadata: all imputed cells with
    # source provenance
    imputation_metadata_df = build_imputation_metadata_dfs(
        target_imputed_path=imputed_dataset_uri,
        sampled_target_uri=sampled_target_uri,
        target_profile=dataset_profile,
    )
    # detect imputation quality signals in imputed df
    signals_struct, postprocess_struct = build_signals_and_postprocess_struct(
        imputation_metadata_df=imputation_metadata_df,
        target_profile=dataset_profile,
        sources_metadata=state.raw_state.sources_metadata,
    )

    # compute confidence scores and add `confidence_evidence`
    # col to imputed df
    imputed_df = add_confidence_to_imputed(
        signal_scores=signals_struct,
        imputed_file_path=imputed_dataset_uri,
    )

    # build standardized tmp output path for scored dataset
    output_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='confidence_scorer',
        step_name='add_confidence',
        ext='parquet',
    )

    # write scored df to the new path as parquet
    write_dataframe_to_tmp(imputed_df, output_path, format='parquet')

    # Upload intermediary file to S3 for persistence
    upload_to_s3(
        local_path=str(output_path),
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        max_retries=1,  # No retry - intermediary is non-critical
    )

    return {
        'scoring_result': ScoringResult(
            scored_dataset_uri=str(output_path),
            postprocess=json_safe_nested_primitives(postprocess_struct),
        )
    }
