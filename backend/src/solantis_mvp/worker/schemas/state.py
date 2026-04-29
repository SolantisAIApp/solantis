from pathlib import Path
from typing import Annotated, Any, Dict, Literal, Optional, Union

from pydantic import BaseModel, field_validator

from solantis_mvp.config import PARQUET_MAGIC_BYTE as MAGIC_BYTE
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import (
    PlanUnion,
    SampleImputationPlan,
)
from solantis_mvp.worker.schemas.null_reports import (
    AlignedNullReport,
    MissingValueReport,
    ValidatedMissingValueReport,
)
from solantis_mvp.worker.schemas.profiler_models import (
    MarkerClassificationOutput,
)
from solantis_mvp.worker.schemas.run_results import (
    FullRunResult,
    SampleRunResult,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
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

    # raw profiler LLM classification (confirmed + rejected markers with
    # rationales), populated by profiler node. Forwarded to SampleRunResult
    # so the full-dataset graph can rebuild its aligned artifacts from the
    # raw dataset + this classification.
    marker_classification: Optional[MarkerClassificationOutput] = None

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


class ScoringResult(BaseModel):
    """Output of the confidence_scorer node."""

    scored_dataset_uri: str
    postprocess: Dict[str, Any]


class GraphError(BaseModel):
    """Structured error produced by the imputation core subgraph."""

    error_type: Literal[
        'planning_failure',
        'template_failure',
        'code_failure',
        'qc_failure',
        'timeout',
        'runtime_error',
        'dispatch_failure',
    ]
    source_node: str  # which node produced the error
    step_id: Optional[str] = None  # which step it relates to, if applicable
    reason: str  # human readable explanation
    attempts_made: int  # how many retries happened before failure


class ImputationCoreState(BaseModel):
    """State for the imputation core subgraph. Fields shared with
    SampleGraphState and FullDatasetGraphState pass through via key-name
    match.
    """

    # inputs (read from parent)
    target_dataset_uri: Optional[str] = None
    # s3:// URI of the same dataset as target_dataset_uri, for the
    # notebook worker to read (it can't see the graph worker's /tmp)
    target_s3_uri: Optional[str] = None
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    sample_json: Optional[str] = None
    missing_value_report: Optional[AlignedNullReport] = None
    dataset_profile: Optional[DatasetProfile] = None
    sources_metadata: Optional[list[SourceMetadata]] = []
    user_context: Optional[str] = None
    graph_mode: Literal['sample', 'full']

    # planner writes here, plan reviewer reads from here
    pending_plan: Optional[PlanUnion] = None

    # plan reviewer rejection — planner reads from here
    plan_review_feedback: Optional[list[str]] = None

    # plan reviewer writes here on approval — this is the official plan
    plan: Optional[PlanUnion] = None

    # per-step execution tracker — dispatcher and workers write here
    step_statuses: Annotated[list[StepStatus], merge_step_statuses] = []

    # S3 URI of the running base dataset, accumulating each step's
    # target_columns as steps complete
    merged_dataset_uri: Optional[str] = None

    # set of step_ids already merged into merged_dataset_uri;
    # reducer unions new ids with existing across dispatcher invocations
    merged_step_ids: Annotated[set[str], lambda a, b: a | b] = set()

    # outputs (written back to parent)
    error: Optional[GraphError] = None
    imputed_dataset_uri: Optional[str] = None

    # only populated in full dataset graph
    sample_plan: Optional[SampleImputationPlan] = None
    # passthrough from FullDatasetGraphState so the dispatcher can
    # look up the prior notebook URI by step_id for reuse/adapt steps
    sample_notebooks: Optional[Dict[str, str]] = None

    # passthrough from FullDatasetGraphState; used by planner node
    confidence_threshold: Optional[float] = None


class BaseGraphState(BaseModel):
    """Fields shared between SampleGraphState and FullDatasetGraphState.

    Nodes and edges that only depend on these fields
    (route_imputation_core_result, confidence_scorer, graph_output_handler)
    type their signature against BaseGraphState so they work in both graphs
    without duplication.
    """

    # subgraph inputs (key-match passthrough to ImputationCoreState)
    target_dataset_uri: Optional[str] = None
    target_s3_uri: Optional[str] = None
    # initial running base dataset for step merging; sampler /
    # full_run_bootstrapper set this to target_s3_uri
    merged_dataset_uri: Optional[str] = None
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    sources_metadata: Optional[list[SourceMetadata]] = []
    user_context: Optional[str] = None
    dataset_profile: Optional[DatasetProfile] = None
    missing_value_report: Optional[AlignedNullReport] = None
    # local /tmp path to the raw user upload (pre-preprocessing)
    local_raw_dataset_uri: Optional[str] = None
    # graph mode discriminator — namespaces S3 paths so sample and full
    # runs sharing a run_id don't overwrite each other. Fixed per subclass.
    graph_mode: Literal['sample', 'full']

    # subgraph outputs (key-match writeback from ImputationCoreState)
    plan: Optional[PlanUnion] = None
    step_statuses: Annotated[list[StepStatus], merge_step_statuses] = []
    imputed_dataset_uri: Optional[str] = None
    error: Optional[GraphError] = None

    # shared postprocess outputs
    scoring_result: Optional[ScoringResult] = None
    final_response: Optional[Union[SampleRunResult, FullRunResult]] = None


class SampleGraphState(BaseGraphState):
    """State for the sample graph: extends the shared base with the
    preprocessing stages (load_null_profiler → profiler → sampler) and the
    sample-derived artifacts the subgraph consumes via key-match
    passthrough.
    """

    graph_mode: Literal['sample', 'full'] = 'sample'

    input_state: InputState
    raw_state: Optional[RawState] = None

    # sample-derived artifact produced by sampler, consumed by subgraph
    sample_json: Optional[str] = None


class FullDatasetGraphState(BaseGraphState):
    """State for the full-dataset graph.

    Carries sample-run artifacts (plan + notebooks + marker
    classification) alongside the raw full dataset. The
    full_run_bootstrapper node populates dataset_profile and
    missing_value_report on the nullified full dataset before the
    subgraph runs.
    """

    graph_mode: Literal['sample', 'full'] = 'full'

    # sample-run artifacts (populated by the Celery task from SampleRunResult)
    sample_plan: Optional[SampleImputationPlan] = None
    sample_notebooks: Optional[Dict[str, str]] = None
    marker_classification: Optional[MarkerClassificationOutput] = None

    # user-provided full-run knob (not consumed yet, future story)
    confidence_threshold: Optional[float] = None


class RunCfg(BaseModel):
    """Run configuration for the graph."""

    thread_id: str
