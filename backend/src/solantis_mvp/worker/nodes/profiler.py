import logging
from typing import cast

import polars as pl
from langchain_core.messages import ToolMessage

from solantis_mvp.worker.helpers.dataset_exploration import (
    advanced_dataset_exploration,
)
from solantis_mvp.worker.helpers.dataset_profile import (
    create_dataset_profile,
)
from solantis_mvp.worker.helpers.llm_config import (
    get_profiler_marker_validator_llm,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    build_null_candidate_profiles,
    build_validated_report,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.helpers.source_profiling import (
    build_source_preview_xml,
    read_source_file_metadata,
)
from solantis_mvp.worker.schemas.profiler_models import (
    MarkerClassificationOutput,
    SourceSemanticHandles,
)
from solantis_mvp.worker.schemas.state import RawState, SampleGraphState

log = logging.getLogger('horizon.graph')

SEMANTIC_HANDLE_SYSTEM_PROMPT = """<role>
You assign short semantic names to source datasets.
</role>
<objective>
For each source, generate one unique snake_case identifier that
describes what the source most likely contains in the real world.
</objective>
<naming_rules>
- Use valid Python-style snake_case.
- Use at most 4 words.
- Prefer concrete, content-based names such as customer_orders,
  employee_payroll, support_tickets, or product_catalog.
- Choose names based on this priority:
  1. the real-world entities or documents represented
  2. the domain or business concept
- Avoid vague or structural terms such as data, dataset, file, table,
  source, records, content, raw, info, or misc.
- Do not name the source by file format, storage location, or
  technical structure unless that is the only meaningful signal.
- Base the name only on the provided preview.
- Names must be unique across all sources shown.
</naming_rules>
<ambiguity_handling>
If a source is ambiguous, choose the broadest accurate name supported
by the preview. If two sources appear very similar, keep the names
semantically consistent and distinguish them using the smallest
meaningful difference.
</ambiguity_handling>
<output>Return only the generated name for each source.</output>""".strip()


def profiler(state: SampleGraphState) -> dict:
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
    classification = cast(
        MarkerClassificationOutput,
        llm.with_structured_output(MarkerClassificationOutput).invoke(
            local_messages
        ),
    )

    for item in classification.classifications:
        status = '✅ CONFIRMED MISSING' if item.is_missing else '❌ NOT MISSING'
        log.warning(
            f'🔍 [profiler] marker classification {status} | '
            f'column={item.column_name!r} marker={item.marker_string!r} | '
            f'rationale={item.rationale!r}'
        )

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

    # --- semantic source handle generation ---
    # batch all non-target sources into one LLM call to generate descriptive
    # snake_case names the planner can reason with
    non_target_sources = [
        src
        for src in raw_state.sources_metadata
        if src.source_handle != 'target'
    ]

    if non_target_sources:
        source_preview_xml = build_source_preview_xml(non_target_sources)
        source_handle_prompt = build_prompt_messages(
            prompt_ids=[
                'profiler_source_naming_system',
                'profiler_source_naming_user',
            ],
            values_by_prompt={
                'profiler_source_naming_user': {
                    'source_preview': source_preview_xml,
                },
            },
        )
        semantic_handles = cast(
            SourceSemanticHandles,
            # reuse the same LLM instance as for marker validation; this
            # may be changed post MVP
            llm.with_structured_output(SourceSemanticHandles).invoke(
                source_handle_prompt
            ),
        )
        # create a map of original handles to semantic handles and descriptions
        # from structured LLM output
        semantic_map = {
            item.original_handle: (item.semantic_handle, item.description)
            for item in semantic_handles.sources
        }
        updated_sources_metadata = [
            src.model_copy(
                update={
                    'semantic_handle': semantic_map[src.source_handle][0],
                    'description': semantic_map[src.source_handle][1],
                }
            )
            # add the semantic handle and description to the source metadata
            # for each source that was successfully named
            if src.source_handle in semantic_map
            else src
            for src in raw_state.sources_metadata
        ]
    else:
        updated_sources_metadata = list(raw_state.sources_metadata)

    # enrich all sources with schema metadata; for target reuse the df
    # already in memory to avoid a redundant parquet read
    target_schema_info = {
        'n_rows': df.height,
        'n_cols': df.width,
        'column_names': df.columns,
        'column_dtypes': {
            col: str(dtype) for col, dtype in zip(df.columns, df.dtypes)
        },
    }
    enriched_sources_metadata = []
    for src in updated_sources_metadata:
        if src.source_handle == 'target':
            enriched_sources_metadata.append(
                src.model_copy(update={'schema_info': target_schema_info})
            )
            continue
        try:
            schema_info = read_source_file_metadata(src)
            enriched_sources_metadata.append(
                src.model_copy(update={'schema_info': schema_info})
            )
        except Exception as e:
            log.warning(
                f'[profiler] ⚠️ could not read schema metadata for '
                f'{src.source_handle!r}: {e}'
            )
            enriched_sources_metadata.append(src)

    updated_raw_state = raw_state.model_copy(
        update={
            'validated_missing_value_report': validated_missing_value_report,
            'dataset_profile': dataset_profile,
            'sources_metadata': enriched_sources_metadata,
        },
    )

    return {'raw_state': updated_raw_state}
