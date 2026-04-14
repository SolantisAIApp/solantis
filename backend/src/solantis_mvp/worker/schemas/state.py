from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, field_validator, model_validator

from solantis_mvp.config import PARQUET_MAGIC_BYTE as MAGIC_BYTE
from solantis_mvp.worker.schemas.imputation_plan import ImputationPlan
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    merge_step_statuses,
)


class InputState(BaseModel):
    """Input state for the graph."""

    user_id: str
    target_uri: str
    # list of source file URIs, required in this version, later will be optional
    source_uris: list[str]
    run_id: str

    # use simple non-io checks here, don't validate the source URIs here,
    # as this structure will be changed in the next version
    @field_validator('target_uri')
    @classmethod
    def must_be_parquet_or_csv_and_s3(cls, v: str) -> str:
        if not v.startswith('s3://'):
            raise ValueError('target_uri must start with s3://')
        if not v.lower().endswith(('.csv', '.parquet')):
            raise ValueError('target_uri must end in .csv or .parquet')
        return v


# (start_row, end_row) spans, both indices inclusive
ColRLE = list[tuple[int, int]]

# same (start_row, end_row) format, named separately for call-site clarity
DatasetRLE = list[tuple[int, int]]


class TypedColMissingReport(BaseModel):
    """Per-column profile for typed nulls (Polars null and float NaN)."""

    raw_dtype: str
    null_count: int
    null_pct: float
    first_null_row: Optional[int] = None
    last_null_row: Optional[int] = None
    # keys: 'null' (from is_null()), 'nan' (from is_nan() on floats)
    # spans are (start_row, end_row) inclusive
    rle_by_type: Dict[str, ColRLE]


class MarkerColMissingReport(BaseModel):
    """Per-column profile for string marker nulls (e.g. 'N/A', 'unknown')."""

    raw_dtype: str
    null_count: int
    null_pct: float
    first_null_row: Optional[int] = None
    last_null_row: Optional[int] = None
    # keys: marker strings e.g. 'na', 'none', 'unknown'
    # spans are (start_row, end_row) inclusive
    rle_by_marker: Dict[str, ColRLE]


class TypedNullReport(BaseModel):
    """Dataset-level report for typed nulls (Polars null and float NaN)."""

    null_count: int
    null_pct: float
    rows_with_nulls: DatasetRLE
    columns: Dict[str, TypedColMissingReport]


class MarkerNullReport(BaseModel):
    """Dataset-level report for string marker nulls."""

    null_count: int
    null_pct: float
    markers_used: list[str]
    high_confidence_markers: list[str]
    ambiguous_markers: list[str]
    rows_with_nulls: DatasetRLE
    columns: Dict[str, MarkerColMissingReport]

    @model_validator(mode='after')
    def ensure_unique_markers(self) -> 'MarkerNullReport':
        if len(self.markers_used) != len(set(self.markers_used)):
            raise ValueError('markers_used must be unique')
        return self


class MissingValueReport(BaseModel):
    """Dataset missing values profile, split by null type."""

    n_rows: int
    n_cols: int
    typed_null_report: TypedNullReport
    marker_null_report: MarkerNullReport


class ValidatedMarkerNullReport(BaseModel):
    """MarkerNullReport filtered to LLM-confirmed markers only."""

    null_count: int
    null_pct: float
    markers_used: list[str]
    rows_with_nulls: DatasetRLE
    columns: Dict[str, MarkerColMissingReport]


class ValidatedMissingValueReport(BaseModel):
    """MissingValueReport with marker_null_report filtered to confirmed
    markers."""

    n_rows: int
    n_cols: int
    typed_null_report: TypedNullReport
    marker_null_report: ValidatedMarkerNullReport


class WorkflowColNullReport(BaseModel):
    """Per-column null summary for the working (aligned + optionally sampled)
    dataset. Positional indices reference rows in aligned_df."""

    name: str
    null_count: int
    null_pct: str  # pre-formatted e.g. "1.9%"
    pattern: Literal['single_block', 'multi_block', 'scattered']
    spans: list[
        tuple[int, int]
    ]  # (start_row, end_row) inclusive, within aligned_df


class WorkflowNullReport(BaseModel):
    """Null summary for the working dataset — built after nullification and
    optional sampling. Replaces ValidatedMissingValueReport for the JSON
    sample and planner prompt paths: marker/typed distinction is gone (all
    markers already converted to typed nulls), and indices are always valid
    for aligned_df."""

    n_rows: int
    n_cols: int  # excludes solantis_id
    null_count: int
    null_pct: str  # pre-formatted e.g. "0.24%"
    rows_with_nulls: list[tuple[int, int]]
    columns: list[
        WorkflowColNullReport
    ]  # sorted desc by null_count; only cols with nulls


class ColumnProfile(BaseModel):
    """Characteristics profile for a single column."""

    dtype: str
    kind: Literal['numeric', 'categorical', 'string', 'date', 'other']

    # Numeric-specific (optional)
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None

    # Categorical-specific (optional)
    domain: Optional[List[Any]] = None

    # String-specific (optional)
    max_length: Optional[int] = None
    avg_length: Optional[int] = None


class DatasetProfile(BaseModel):
    """Dataset characteristics profile from cleaned data."""

    columns: Dict[str, Dict[str, Any]]


# create schema for a user-supplied source with metadata
class SourceMetadata(BaseModel):
    """Metadata for a source dataset."""

    uri: str  # /tmp path, will be written to by the load_null_profiler node
    source_handle: str  # sanitized name for LLM reference (e.g., 'sales_data')
    original_filename: str  # original filename as submitted by the user
    semantic_handle: Optional[str] = None  # LLM-generated, planner-facing
    description: Optional[str] = None  # LLM-generated prose description
    # populated by the profiler node — shape varies by source type:
    # tabular (CSV/Parquet): {'n_rows': int, 'n_cols': int,
    #                         'column_names': list[str],
    #                         'column_dtypes': dict[str, str]}
    # JSON:                  {'n_records': int, 'fields': list[str]}
    # document:              {'n_pages': int, 'detected_language': str}
    schema_info: Optional[Dict[str, Any]] = None


class RawState(BaseModel):
    local_target_uri: str
    missing_value_report: MissingValueReport

    # list of metadata for user-supplied sources, will be written to by the
    # load_null_profiler node, mandatory for V0, then optional in V1
    sources_metadata: list[SourceMetadata]

    # validated marker null report, populated by profiler node
    validated_missing_value_report: Optional[ValidatedMissingValueReport] = None

    # dataset characteristics profile, populated by profiler node
    dataset_profile: Optional[DatasetProfile] = None

    @field_validator('local_target_uri')
    def tmp_parquet_exists(cls, v: str) -> str:
        p = Path(v)
        if not p.as_posix().startswith('/tmp/'):
            raise ValueError('file must live under /tmp')
        if p.suffix.lower() != '.parquet':
            raise ValueError(f'{v} does not end in .parquet')
        if p.stat().st_size < 8:
            raise ValueError('file is too small to be valid Parquet')
        with p.open('rb') as f:
            head = f.read(4)
            f.seek(-4, 2)
            tail = f.read(4)
        if head != MAGIC_BYTE or tail != MAGIC_BYTE:
            raise ValueError(
                f'{v} is not a valid Parquet file (magic bytes missing)'
            )
        return v


class FinalResponse(BaseModel):
    """Final structured response for UI rendering."""

    # TODO: Presigned download URLs — only populated in the full dataset
    # graph run. Not yet implemented.
    result_dataset_parquet_uri: Optional[str] = None
    result_dataset_csv_uri: Optional[str] = None
    preview: Optional[Dict[str, Any]] = None  # preview data for table rendering
    text_summary_md: Optional[str] = None  # cleaned markdown summary
    run_stats: Optional[Dict[str, Any]] = None  # deterministic run statistics
    errors: Optional[List[Dict[str, Any]]] = None  # error state for API


class WorkflowState(BaseModel):
    """Holding pen for legacy planner/executor fields.

    Not written by any live node in stub mode. The real imputation core
    subgraph (epic #309) will replace these fields with its own
    representation; this whole class will be deleted in the cleanup story
    that wires the real subgraph in.

    Field consumers (all bypassed in stub mode):
    - working_target_uri: read by confidence_scorer + graph_output_handler
    - text_output: read by graph_output_handler — feeds final_response.
      text_summary_md but no longer produced by any node, so always None
      until #329 lands the multi-source summary construction.
    - postprocess: written by confidence_scorer; read by graph_output_handler
      and helpers/output_data.validate_imputation_quality
    """

    working_target_uri: Optional[str] = None
    text_output: Optional[str] = None
    postprocess: Optional[Dict[str, Any]] = None


class GraphError(BaseModel):
    """Structured error produced by the imputation core subgraph."""

    error_type: Literal[
        'planning_failure',
        'template_failure',
        'code_failure',
        'qc_failure',
        'timeout',
        'runtime_error',
    ]
    source_node: str  # which node produced the error
    step_id: Optional[str] = None  # which step it relates to, if applicable
    reason: str  # human readable explanation
    attempts_made: int  # how many retries happened before failure


class ImputationCoreState(BaseModel):
    """State for the imputation core subgraph. Fields shared with
    SampleGraphState pass through via key-name match.
    """

    # inputs (read from parent)
    target_dataset_url: Optional[str] = None
    run_id: Optional[str] = None
    sample_json: Optional[str] = None
    sample_validated_null_report: Optional['WorkflowNullReport'] = None
    sample_dataset_profile: Optional['DatasetProfile'] = None
    source_uris: Optional[list[str]] = []
    sources_metadata: Optional[list[SourceMetadata]] = []
    user_context: Optional[str] = None

    # planner writes here, plan reviewer reads from here
    pending_plan: Optional[ImputationPlan] = None

    # plan reviewer rejection — planner reads from here
    plan_review_feedback: Optional[list[str]] = None

    # plan reviewer writes here on approval — this is the official plan
    plan: Optional[ImputationPlan] = None

    # per-step execution tracker — dispatcher and workers write here
    step_statuses: Annotated[list[StepStatus], merge_step_statuses] = []

    # outputs (written back to parent)
    error: Optional[GraphError] = None
    final_dataset_uri: Optional[str] = None

    # only populated in full dataset graph
    sample_plan: Optional[ImputationPlan] = None


class SampleGraphState(BaseModel):
    input_state: InputState
    raw_state: Optional[RawState] = None
    workflow_state: Optional[WorkflowState] = None

    # subgraph-shared fields (key-match passthrough with ImputationCoreState)
    target_dataset_url: Optional[str] = None
    run_id: Optional[str] = None
    sample_json: Optional[str] = None
    sample_validated_null_report: Optional[WorkflowNullReport] = None
    sample_dataset_profile: Optional[DatasetProfile] = None
    source_uris: Optional[list[str]] = []
    sources_metadata: Optional[list[SourceMetadata]] = []
    user_context: Optional[str] = None
    error: Optional[GraphError] = None
    final_dataset_uri: Optional[str] = None

    # postprocessing output (consumed by stream_graph for the API response)
    final_response: Optional[FinalResponse] = None

    # TODO: DEBUG ONLY — remove before merging into MVP branch
    # added to surface subgraph plan + step statuses in the API response
    plan: Optional[ImputationPlan] = None
    step_statuses: list[StepStatus] = []
    # TODO: DEBUG ONLY — remove before merging END


class RunCfg(BaseModel):
    """Run configuration for the graph."""

    thread_id: str
    checkpoint_ns: str = 'dev'
