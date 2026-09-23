import logging
from typing import cast

import polars as pl

from solantis_mvp.worker.helpers.dataset_profile import (
    create_dataset_profile,
)
from solantis_mvp.worker.helpers.llm_config import (
    get_profiler_llm,
)
from solantis_mvp.worker.helpers.llm_cost import (
    measure_node_runtime,
    record_unmeasured_call,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.helpers.source_profiling import (
    build_source_preview_xml,
    read_source_file_metadata,
)
from solantis_mvp.worker.schemas.profiler_models import (
    SourceSemanticHandles,
)
from solantis_mvp.worker.schemas.state import RawState, SampleGraphState

log = logging.getLogger('solantis.graph')


@measure_node_runtime('profiler')
def profiler(state: SampleGraphState) -> dict:
    """Profile the target dataset and name the user-supplied sources.

    Reads: raw_state.local_target_uri, raw_state.sources_metadata
    Writes: raw_state.dataset_profile, raw_state.sources_metadata
    """
    if state.raw_state is None:
        raise ValueError('raw_state required for profiler')

    raw_state: RawState = state.raw_state
    lazy_target = pl.scan_parquet(raw_state.local_target_uri)

    # --- dataset profile ---

    # returns a DatasetProfile Pydantic model instance
    dataset_profile = create_dataset_profile(lazy_target)

    # --- semantic source handle generation ---
    # batch all non-target sources into one LLM call to generate descriptive
    # snake_case names the planner can reason with
    non_target_sources = [
        src
        for src in raw_state.sources_metadata
        if src.source_handle != 'target_internal'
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
        llm = get_profiler_llm()
        # TODO: measure structured output calls too; their cost is not in
        # the run's cost table yet, only counted as unmeasured
        record_unmeasured_call('profiler')
        semantic_handles = cast(
            SourceSemanticHandles,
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

    # attach row count, column count, column names and dtypes to every
    # source; the target's come from the scan already open here
    target_schema = lazy_target.collect_schema()
    target_schema_info = {
        'n_rows': lazy_target.select(pl.len()).collect().item(),
        'n_cols': len(target_schema),
        'column_names': target_schema.names(),
        'column_dtypes': {
            name: str(dtype) for name, dtype in target_schema.items()
        },
    }
    enriched_sources_metadata = []
    for src in updated_sources_metadata:
        if src.source_handle == 'target_internal':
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
            'dataset_profile': dataset_profile,
            'sources_metadata': enriched_sources_metadata,
        },
    )

    return {'raw_state': updated_raw_state}
