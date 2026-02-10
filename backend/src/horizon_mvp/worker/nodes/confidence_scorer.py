from horizon_mvp.config import settings as app_settings
from horizon_mvp.helpers.file_storage import upload_to_s3
from horizon_mvp.worker.helpers.imputation_metadata import (
    add_confidence_to_imputed,
    build_imputation_metadata_dfs,
    build_signals_and_postprocess_struct,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    align_df_to_profile,
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.state import GraphState


def confidence_scorer(state: GraphState) -> dict:
    # type guards: workflow_state and raw_state guaranteed by earlier nodes
    assert state.workflow_state is not None
    assert state.raw_state is not None

    # raise if required fields are missing
    if state.raw_state.dataset_profile is None:
        raise ValueError('dataset_profile required for confidence_scorer')
    # at this point the final response must be partiially
    # populated by the planner node
    if state.workflow_state.final_response is None:
        raise ValueError('final_response required for confidence_scorer')

    # check if planner signaled error (working_target_uri is None)
    if state.workflow_state.working_target_uri is None:
        # planner already set error in final_response.postprocess and set
        # working_target_uri to None - pass through unchanged for next node
        # to consume. returning {'workflow_state': state.workflow_state}
        # explicitly preserves the error state without modifications
        return {'workflow_state': state.workflow_state}

    # proceed with normal processing - planner verified file exists
    working_target_uri = state.workflow_state.working_target_uri

    # get dataset profile from state (created by profiler node)
    dataset_profile = state.raw_state.dataset_profile

    # build imputation metadata: all imputed cells with optional sources
    imputation_metadata_df = build_imputation_metadata_dfs(
        target_imputed_path=working_target_uri,
        target_raw_path=state.raw_state.local_target_uri,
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

    # align datatypes to schema data types before potential
    #  CSV to Parquet conversion
    imputed_df = align_df_to_profile(imputed_df, dataset_profile)

    # write updated imputed df to the new path as parquet file, for both parquet
    # and csv files
    write_dataframe_to_tmp(imputed_df, output_path, format='parquet')

    # Upload intermediary file to S3 for persistence (no retry - non-critical)
    upload_to_s3(
        local_path=str(output_path),
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='intermediary',
        max_retries=1,  # No retry - intermediary is non-critical
    )

    # update final_response with result_dataset_uri and postprocess
    # keep other fields added by previous nodes untouched by copying
    updated_final_response = state.workflow_state.final_response.model_copy(
        update={
            # NOTE: this overwrites the postprocess struct, must be changed
            # if this behaviour is not desired in the future
            'postprocess': postprocess_struct,
        }
    )

    # update workflow_state with both URIs
    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'working_target_uri': str(output_path),
            'final_response': updated_final_response,
        }
    )

    return {'workflow_state': updated_workflow_state}
