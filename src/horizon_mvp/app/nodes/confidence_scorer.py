from datetime import datetime, timezone
from pathlib import Path

from horizon_mvp.app.helpers.imputation_metadata import (
    add_confidence_to_imputed,
    build_signals_and_postprocess_struct,
    build_source_metadata_df,
)
from horizon_mvp.app.schemas.state import GraphState


def confidence_scorer(state: GraphState) -> dict:
    # type guards: workflow_state and raw_state guaranteed by earlier nodes
    assert state.workflow_state is not None
    assert state.raw_state is not None

    # raise if required fields are missing
    if state.raw_state.dataset_profile is None:
        raise ValueError('dataset_profile required for confidence_scorer')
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

    # build source metadata df from imputed dataset (all source annotations)
    sources_metadata_df = build_source_metadata_df(
        target_imputed_path=working_target_uri,
        target_raw_path=state.raw_state.local_target_uri,
        target_profile=dataset_profile,
    )
    # detect imputation quality signals in imputed df
    signals_struct, postprocess_struct = build_signals_and_postprocess_struct(
        sources_metadata_df=sources_metadata_df,
        target_profile=dataset_profile,
    )

    # compute confidence scores and add `confidence_evidence` col to imputed df
    imputed_df = add_confidence_to_imputed(
        signal_scores=signals_struct,
        imputed_file_path=working_target_uri,
    )

    # build output path: /tmp/horizon/{node_name}-{timestamp}.parquet
    ts = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
    # this must be replaced with a stable node ID, not defined inline in MVP
    node_name = 'confidence_score'
    out_dir = Path('/tmp/horizon')
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f'{node_name}-{ts}.parquet'

    # write updated imputed df to the new path
    imputed_df.write_parquet(out_path)

    # update final_response with result_dataset_uri and postprocess
    # keep other fields added by previous nodes untouched by copying
    updated_final_response = state.workflow_state.final_response.model_copy(
        update={
            'result_dataset_uri': str(out_path),
            'postprocess': postprocess_struct,
        }
    )

    # update workflow_state with both URIs
    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'working_target_uri': str(out_path),  # Keep current
            'final_response': updated_final_response,  # Set final
        }
    )

    return {'workflow_state': updated_workflow_state}
