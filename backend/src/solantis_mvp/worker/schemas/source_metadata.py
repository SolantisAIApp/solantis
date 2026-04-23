"""Schema for source dataset metadata."""

from typing import Any, Dict, Optional

from pydantic import BaseModel


class SourceMetadata(BaseModel):
    """Metadata for a source dataset."""

    uri: str  # /tmp path, will be written to by the load_null_profiler node
    # s3:// URI of the same file, for cross-worker access
    s3_uri: Optional[str] = None
    source_handle: str  # sanitized name for LLM reference (e.g., 'sales_data')
    original_filename: str  # original filename as submitted by the user
    # lowercase extension of the user's original upload without the dot
    # (e.g. 'csv', 'parquet', 'json'). populated by load_null_profiler from
    # the s3 URI. used by build_run_stats to report the input format.
    file_type: Optional[str] = None
    semantic_handle: Optional[str] = None  # LLM-generated, planner-facing
    description: Optional[str] = None  # LLM-generated prose description
    # populated by the profiler node — shape varies by source type:
    # tabular (CSV/Parquet): {'n_rows': int, 'n_cols': int,
    #                         'column_names': list[str],
    #                         'column_dtypes': dict[str, str]}
    # JSON:                  {'n_records': int, 'fields': list[str]}
    # document:              {'n_pages': int, 'detected_language': str}
    schema_info: Optional[Dict[str, Any]] = None
