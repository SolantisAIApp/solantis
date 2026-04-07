from solantis_mvp.helpers.file_storage import upload_to_s3
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.imputation_metadata import (
    add_confidence_to_imputed,
    build_imputation_metadata_dfs,
    build_signals_and_postprocess_struct,
)
from solantis_mvp.worker.helpers.sanitize import json_safe_nested_primitives
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from solantis_mvp.worker.schemas.state import GraphState


def confidence_scorer(state: GraphState) -> dict:
    # type guards: workflow_state and raw_state guaranteed by earlier nodes
    assert state.workflow_state is not None
    assert state.raw_state is not None

    # raise if required fields are missing
    if state.raw_state.dataset_profile is None:
        raise ValueError('dataset_profile required for confidence_scorer')
    # TODO: replace with evaluator node + conditional edge after
    # planner. Currently passes through on the first failure.
    # Future: evaluator retries the planner up to max attempts,
    # only routing to output_handler (not here) once retries are
    # exhausted — errors should never reach confidence_scorer.
    if state.workflow_state.working_target_uri is None:
        return {'workflow_state': state.workflow_state}

    # proceed with normal processing - planner verified file exists
    working_target_uri = state.workflow_state.working_target_uri

    # get dataset profile from state (created by profiler node)
    dataset_profile = state.raw_state.dataset_profile

    if state.workflow_state.sampled_target_uri is None:
        raise ValueError(
            'sampled_target_uri required for confidence_scorer (set by sampler)'
        )
    sampled_target_uri = state.workflow_state.sampled_target_uri

    # build imputation metadata: all imputed cells with optional ws
    imputation_metadata_df = build_imputation_metadata_dfs(
        target_imputed_path=working_target_uri,
        sampled_target_uri=sampled_target_uri,
        target_profile=dataset_profile,
    )
    # detect imputation quality signals in imputed df
    signals_struct, postprocess_struct = build_signals_and_postprocess_struct(
        imputation_metadata_df=imputation_metadata_df,
        target_profile=dataset_profile,
        sources_metadata=state.raw_state.sources_metadata,
    )

    # compute confidence scores and add `confidence_evidence` col to imputed df
    imputed_df = add_confidence_to_imputed(
        signal_scores=signals_struct,
        imputed_file_path=working_target_uri,
    )

    # the planner LLM adds a `confidence` column with its self-reported
    # confidence. rename to `planner_confidence` to make clear this is
    # the LLM's subjective estimate, not the objective confidence score.
    # only rename if not already present in the raw dataset
    raw_cols = set(dataset_profile.columns.keys())
    if 'confidence' in imputed_df.columns and 'confidence' not in raw_cols:
        imputed_df = imputed_df.rename(
            {'confidence': 'planner_confidence'},
        )

    # build standardized tmp output path for updated dataset
    output_path = generate_tmp_path(
        user_id=state.input_state.user_id,
        run_id=state.input_state.run_id,
        file_type='target',
        node_name='confidence_scorer',
        step_name='add_confidence',
        ext='parquet',
    )

    # write updated imputed df to the new path as parquet file, for both parquet
    # and csv files
    write_dataframe_to_tmp(imputed_df, output_path, format='parquet')

    # Upload intermediary file to S3 for persistence
    upload_to_s3(
        local_path=str(output_path),
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        max_retries=1,  # No retry - intermediary is non-critical
    )

    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'working_target_uri': str(output_path),
            'postprocess': json_safe_nested_primitives(postprocess_struct),
        }
    )

    return {'workflow_state': updated_workflow_state}
