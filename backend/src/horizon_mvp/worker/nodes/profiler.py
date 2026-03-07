import logging

import polars as pl
from langgraph.runtime import Runtime

from horizon_mvp.worker.helpers.dataset_profile import (
    create_dataset_profile,
)
from horizon_mvp.worker.helpers.llm_config import (
    get_profiler_marker_validator_llm,
)
from horizon_mvp.worker.helpers.missing_value_report import (
    build_null_candidate_profiles,
)
from horizon_mvp.worker.helpers.prompt_builder import build_prompt_messages
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState, RawState

log = logging.getLogger('horizon.graph')


def profiler(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Validate missing value report markers and profile the dataset.

    Reads: raw_state.local_target_uri, raw_state.missing_value_report
    Writes: raw_state.validated_missing_value_report,
            raw_state.dataset_profile
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for profiler')

    raw_state: RawState = state.raw_state
    marker_null_report = raw_state.missing_value_report.marker_null_report

    # load local target into memory — used by both validation and profiling
    df = pl.read_parquet(raw_state.local_target_uri)

    null_candidate_profiles_json = build_null_candidate_profiles(
        df, marker_null_report
    )
    messages = build_prompt_messages(
        prompt_ids=[
            'profiler_marker_validator_system',
            'profiler_marker_validator_user',
        ],
        values_by_prompt={
            'profiler_marker_validator_user': {
                'null_candidate_profiles': null_candidate_profiles_json,
            },
        },
    )
    llm = get_profiler_marker_validator_llm()
    response = llm.invoke(messages)
    log.info('marker validator response: %s', response)

    # TODO: parse structured_output tool call from response and build
    # validated_missing_value_report (phase 2)
    dataset_profile = create_dataset_profile(
        df, marker_null_report.markers_used
    )

    updated_raw_state = raw_state.model_copy(
        update={'dataset_profile': dataset_profile},
    )

    return {'raw_state': updated_raw_state}
