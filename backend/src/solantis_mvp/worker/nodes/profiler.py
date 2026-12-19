import logging
from typing import cast

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded

from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.cost_and_runtime import (
    measure_node_runtime,
    record_llm_calls_inside,
)
from solantis_mvp.worker.helpers.dataset_profile import (
    create_dataset_profile,
)
from solantis_mvp.worker.helpers.llm_config import (
    get_profiler_llm,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.helpers.source_profiling import (
    build_source_preview_xml,
    read_source_file_metadata,
)
from solantis_mvp.worker.schemas.profiler_models import (
    SourceSemanticHandles,
)
from solantis_mvp.worker.schemas.state import FillGraphState

log = logging.getLogger('solantis.graph')


@measure_node_runtime('profiler')
def profiler(state: FillGraphState) -> dict:
    """Profile the target dataset and name the user-supplied sources.

    Reads: local_raw_dataset_uri, sources_metadata
    Writes: dataset_profile, sources_metadata
    """
    if state.local_raw_dataset_uri is None:
        raise ValueError('local_raw_dataset_uri required for profiler')
    sources_metadata = state.sources_metadata or []

    target_lf = pl.scan_parquet(state.local_raw_dataset_uri)

    # --- dataset profile ---

    # returns a DatasetProfile Pydantic model instance
    dataset_profile = create_dataset_profile(target_lf)

    # --- semantic source handle generation ---
    # batch all non-target sources into one LLM call to generate descriptive
    # snake_case names the planner can reason with
    non_target_sources = [
        src
        for src in sources_metadata
        if src.source_handle != TARGET_INTERNAL_HANDLE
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
        with record_llm_calls_inside('profiler'):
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
            for src in sources_metadata
        ]
    else:
        updated_sources_metadata = list(sources_metadata)

    # attach row count, column count, column names and dtypes to every
    # source; the target's come from the scan already open here
    target_schema = target_lf.collect_schema()
    target_schema_info = {
        'n_rows': target_lf.select(pl.len()).collect().item(),
        'n_cols': len(target_schema),
        'column_names': target_schema.names(),
        'column_dtypes': {
            name: str(dtype) for name, dtype in target_schema.items()
        },
    }
    enriched_sources_metadata = []
    for src in updated_sources_metadata:
        if src.source_handle == TARGET_INTERNAL_HANDLE:
            enriched_sources_metadata.append(
                src.model_copy(update={'schema_info': target_schema_info})
            )
            continue
        try:
            schema_info = read_source_file_metadata(src)
            enriched_sources_metadata.append(
                src.model_copy(update={'schema_info': schema_info})
            )
        # the graph task's time limit ends the run
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            log.warning(
                f'[profiler] ⚠️ could not read schema metadata for '
                f'{src.source_handle!r}: {e}'
            )
            enriched_sources_metadata.append(src)

    return {
        'dataset_profile': dataset_profile,
        'sources_metadata': enriched_sources_metadata,
    }
