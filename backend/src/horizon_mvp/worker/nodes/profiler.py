import logging

import polars as pl
from langchain_core.messages import ToolMessage

from horizon_mvp.worker.helpers.dataset_exploration import (
    advanced_dataset_exploration,
)
from horizon_mvp.worker.helpers.dataset_profile import (
    create_dataset_profile,
)
from horizon_mvp.worker.helpers.llm_config import (
    get_profiler_marker_validator_llm,
)
from horizon_mvp.worker.helpers.missing_value_report import (
    build_null_candidate_profiles,
    build_validated_report,
)
from horizon_mvp.worker.helpers.prompt_builder import build_prompt_messages
from horizon_mvp.worker.schemas.profiler import MarkerClassificationOutput
from horizon_mvp.worker.schemas.state import GraphState, RawState

log = logging.getLogger('horizon.graph')


def profiler(state: GraphState) -> dict:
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

    # --- marker validation ---

    null_candidate_profiles_json = build_null_candidate_profiles(
        df, marker_null_report
    )
    initial_messages = build_prompt_messages(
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
    llm_with_tools = llm.bind_tools([advanced_dataset_exploration])

    # exploration loop — runs until LLM stops making tool calls,
    # indicating it has enough evidence to classify all pairs.
    # local_messages is never written to state.messages.
    local_messages = list(initial_messages)
    # white True loop runs until a break statement is reached, this is when
    # no more tool calls are made
    while True:
        response = llm_with_tools.invoke(local_messages)
        local_messages.append(response)
        if not response.tool_calls:
            # LLM is done exploring — keep the reasoning in local_messages
            # so with_structured_output sees it and formalises it
            break
        for tool_call in response.tool_calls:
            # pass spec from LLM plus injected args the LLM cannot see
            result = advanced_dataset_exploration.invoke(
                {
                    'spec': tool_call['args']['spec'],
                    'df': df,
                    'marker_null_report': marker_null_report,
                }
            )
            local_messages.append(
                ToolMessage(
                    content=result,
                    tool_call_id=tool_call['id'],
                )
            )

    # local_messages ends with the LLM's reasoning AIMessage. force the
    # final classification into MarkerClassificationOutput so the LLM
    # formalises its reasoning (last AIMessage) into the required schema.
    # returns a Pydantic model instance with classification result
    classification: MarkerClassificationOutput = llm.with_structured_output(
        MarkerClassificationOutput
    ).invoke(local_messages)

    confirmed_pairs = {
        (item.column_name, item.marker_string)
        for item in classification.classifications
        if item.is_missing
    }
    # NOTE: might add an evaluation step here to check the LLMs
    # classification results align with the rationale and data

    # returns a ValidatedMissingValueReport Pydantic model instance
    # creates a version of the MissingValueReport with only the markers
    # that the LLM confirmed as genuine null indicators
    validated_missing_value_report = build_validated_report(
        raw_state.missing_value_report, confirmed_pairs
    )

    # --- dataset profile (uses confirmed markers only) ---

    # returns a DatasetProfile Pydantic model instance
    # uses the markers that the LLM confirmed as genuine null indicators to
    # create the profile
    dataset_profile = create_dataset_profile(
        df,
        validated_missing_value_report.marker_null_report.markers_used,
    )

    updated_raw_state = raw_state.model_copy(
        update={
            'validated_missing_value_report': validated_missing_value_report,
            'dataset_profile': dataset_profile,
        },
    )

    return {'raw_state': updated_raw_state}
