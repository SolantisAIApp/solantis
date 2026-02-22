from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional

from langchain_core.messages import AnyMessage
from langgraph.graph import add_messages
from pydantic import BaseModel, Field, field_validator, model_validator

from horizon_mvp.config import PARQUET_MAGIC_BYTE as MAGIC_BYTE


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


ColRLE = list[tuple[int, int]]


# Define columns dict structure
class ColMissingReport(BaseModel):
    """Per-column missing values profile."""

    raw_dtype: str
    null_count: int
    null_pct: float
    first_null_row: Optional[int] = None
    last_null_row: Optional[int] = None
    rle_by_marker: Dict[str, ColRLE]


# Define RLE structure for per dataset null rows
DatasetRLE = list[tuple[int, int]]


# Define missing value report structure with columns dict and RLE added
class MissingValueReport(BaseModel):
    """Dataset missing values profile."""

    n_rows: int
    n_cols: int
    markers_used: list[str]
    safe_markers: list[str]
    maybe_markers: list[str]
    null_count: int
    null_pct: float
    rows_with_nulls: DatasetRLE
    columns: Dict[str, ColMissingReport]

    @model_validator(mode='after')
    def ensure_unique_markers(self) -> 'MissingValueReport':
        if len(self.markers_used) != len(set(self.markers_used)):
            raise ValueError('markers_used must be unique')
        return self


class ColumnProfile(BaseModel):
    """Characteristics profile for a single column."""

    dtype: str
    kind: Literal['numeric', 'categorical', 'string', 'other']

    # Numeric-specific (optional)
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None

    # Categorical-specific (optional)
    domain: Optional[List[Any]] = None

    # String-specific (optional)
    max_length: Optional[int] = None


class DatasetProfile(BaseModel):
    """Dataset characteristics profile from cleaned data."""

    columns: Dict[str, Dict[str, Any]]


# create schema for a user-supplied source with metadata
class SourceMetadata(BaseModel):
    """Metadata for a source dataset."""

    uri: str  # /tmp path, will be written to by the load_null_profiler node
    source_handle: str  # sanitized name for LLM reference (e.g., 'sales_data')
    # in the future add more properties like type, size_kb, etc.


class RawState(BaseModel):
    local_target_uri: str
    missing_value_report: MissingValueReport

    # list of metadata for user-supplied sources, will be written to by the
    # load_null_profiler node, mandatory for V0, then optional in V1
    sources_metadata: list[SourceMetadata]

    # dataset characteristics profile, populated by profiler node
    dataset_profile: Optional[DatasetProfile] = None

    @field_validator('local_target_uri')
    def tmp_file_exists(cls, v: str) -> str:
        p = Path(v)
        if not p.as_posix().startswith('/tmp/'):
            raise ValueError('file must live under /tmp')
        suffix = p.suffix.lower()
        if suffix not in ('.parquet', '.csv'):
            raise ValueError(f'{v} must end in .parquet or .csv')
        if p.stat().st_size < 4:
            raise ValueError('file is too small to be valid')
        if suffix == '.parquet':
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

    result_dataset_parquet_uri: Optional[str] = None  # S3 URI to result Parquet
    result_dataset_csv_uri: Optional[str] = None  # S3 URI to result CSV
    preview: Optional[Dict[str, Any]] = None  # preview data for table rendering
    text_summary_md: Optional[str] = None  # cleaned markdown summary
    run_stats: Optional[Dict[str, Any]] = None  # deterministic run statistics
    errors: Optional[List[Dict[str, Any]]] = None  # error state for API


class WorkflowState(BaseModel):
    """State for the core imputation workflow
    in the data transformation stage.
    """

    # prompt_ids are used by the prompt_builder to associate prompt templates
    # and values from state with LLM node invocations
    prompt_ids: list[str]
    # current working target dataset URI - updated as nodes process the dataset
    working_target_uri: Optional[str] = None
    # raw LLM output from planner — persisted to S3, not sent to API
    json_output: Optional[Dict] = None
    text_output: Optional[str] = None
    # processing metadata from confidence scorer — consumed by output handler
    postprocess: Optional[Dict[str, Any]] = None
    # retry feedback for planner — contains rationale text for retry prompt
    retry: Optional[Dict[str, Any]] = None
    # final structured response for UI
    final_response: Optional[FinalResponse] = None


class GraphState(BaseModel):
    input_state: InputState
    raw_state: Optional[RawState] = None
    workflow_state: Optional[WorkflowState] = None
    messages: Annotated[list[AnyMessage], add_messages] = Field(
        default_factory=list
    )


class RunCfg(BaseModel):
    """Run configuration for the graph."""

    thread_id: str
    checkpoint_ns: str = 'dev'
