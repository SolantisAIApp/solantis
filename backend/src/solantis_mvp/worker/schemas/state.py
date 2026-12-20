import operator
from pathlib import Path
from typing import Annotated, Any, Dict, Literal, Optional

from pydantic import BaseModel, field_validator

from solantis_mvp.constants import SOURCE_EXTENSIONS, TARGET_EXTENSIONS
from solantis_mvp.schemas.graph_response import RunResult
from solantis_mvp.worker.constants import UncommittedReason
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import EnrichedPlan
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    merge_step_statuses,
)
from solantis_mvp.worker.schemas.user_plan import UserPlan


class InputState(BaseModel):
    """Input state for the graph."""

    user_id: str
    target_uri: str
    # list of source file URIs, empty when the user supplies no sources
    source_uris: list[str]
    run_id: str

    # use simple non-io checks here. this is the graph's entry point and
    # the API is the only ingress, so checking extensions here catches a
    # drift between the API's allowlist and what the pipeline can read
    @field_validator('target_uri')
    @classmethod
    def must_be_parquet_or_csv_and_s3(cls, target_uri: str) -> str:
        if not target_uri.startswith('s3://'):
            raise ValueError('target_uri must start with s3://')
        if Path(target_uri).suffix.lower() not in TARGET_EXTENSIONS:
            raise ValueError(
                f'target_uri must end in one of '
                f'{sorted(TARGET_EXTENSIONS)}, got {target_uri}'
            )
        return target_uri

    @field_validator('source_uris')
    @classmethod
    def sources_must_be_parquet_or_csv_and_s3(
        cls, source_uris: list[str]
    ) -> list[str]:
        for source_uri in source_uris:
            if not source_uri.startswith('s3://'):
                raise ValueError(
                    f'source_uri must start with s3://, got {source_uri}'
                )
            if Path(source_uri).suffix.lower() not in SOURCE_EXTENSIONS:
                raise ValueError(
                    f'source_uri must end in one of '
                    f'{sorted(SOURCE_EXTENSIONS)}, got {source_uri}'
                )
        return source_uris


class ScoringResult(BaseModel):
    """Output of the confidence_scorer node."""

    scored_dataset_uri: str
    postprocess: Dict[str, Any]


class UncommittedFills(BaseModel):
    """How many recovered values one column dropped for one reason.

    step_id names the step whose output the values came from, or is
    None when the drop was detected after execution, in the
    confidence_scorer.
    """

    step_id: Optional[str] = None
    column: str
    reason: UncommittedReason
    count: int


class GraphError(BaseModel):
    """Structured error produced by the pipeline builder subgraph."""

    # planning_failure: no plan to run; execution_failure: no step filled a
    # value; input_failure: the user's dataset or reply can't be used
    error_type: Literal[
        'planning_failure',
        'execution_failure',
        'input_failure',
    ]
    source_node: str  # which node produced the error
    step_id: Optional[str] = None  # which step it relates to, if applicable
    # what went wrong; shown to the user only for an input_failure, so
    # there it is written for the user, elsewhere for the developer
    reason: str


class PipelineBuilderState(BaseModel):
    """State for the pipeline builder subgraph. Fields shared with
    FillGraphState pass through via key-name match.
    """

    # NOTE: missing_value_report and uncommitted_fills are specific to
    # missing value recovery. To serve other tasks they would move into a
    # per-task subclass passed into this state, whose fields decide what
    # nodes do.

    # inputs (read from parent)
    target_dataset_uri: Optional[str] = None
    # s3:// URI of the same dataset as target_dataset_uri, for the
    # notebook worker to read (it can't see the graph worker's /tmp)
    target_s3_uri: Optional[str] = None
    # required: the sampler sets both before the subgraph starts, and every
    # node in it builds S3 keys or local paths from them
    run_id: str
    user_id: str
    sample_json: Optional[str] = None
    # null report for the full target dataset
    missing_value_report: Optional[MissingValueReport] = None
    dataset_profile: Optional[DatasetProfile] = None
    sources_metadata: Optional[list[SourceMetadata]] = []
    user_context: Optional[str] = None

    # planner writes here, human_gate_handler shows it to the user
    pending_plan: Optional[EnrichedPlan] = None
    # plan_translator writes the user-facing version of pending_plan here
    user_plan: Optional[UserPlan] = None

    # feedback on a plan for the planner's fix mode
    # TODO: not yet set; set from the user's requested changes in #339
    plan_review_feedback: Optional[list[str]] = None

    # human_gate_handler writes here on the user's approval — this is the
    # official plan
    plan: Optional[EnrichedPlan] = None

    # how many gates of each kind the user has answered
    gate_counts: dict[str, int] = {}

    # per-step execution tracker — dispatcher and workers write here
    step_statuses: Annotated[list[StepStatus], merge_step_statuses] = []

    # S3 URI of the running base dataset, accumulating each step's
    # target_columns as steps complete
    merged_dataset_uri: Optional[str] = None

    # set of step_ids already merged into merged_dataset_uri;
    # reducer unions new ids with existing across dispatcher invocations
    merged_step_ids: Annotated[set[str], lambda a, b: a | b] = set()

    # the rows (their solantis_idx) and columns the progress page's preview
    # shows. The planner node picks them; None until then
    preview_rows: Optional[list[int]] = None
    preview_columns: Optional[list[str]] = None

    # recovered values dropped at merge; reducer concatenates entries
    # written by concurrent dispatcher invocations
    uncommitted_fills: Annotated[list[UncommittedFills], operator.add] = []

    # outputs (written back to parent)
    error: Optional[GraphError] = None
    result_dataset_uri: Optional[str] = None


class FillGraphState(BaseModel):
    """State of one run of the fill graph: what the run knows about the
    user's uploaded target and sources, the plan that fills the target's
    missing values, and the result handed back to the user.
    """

    input_state: InputState

    # local /tmp path to the raw user upload (pre-preprocessing)
    local_raw_dataset_uri: Optional[str] = None
    # null report for the full target dataset; the mask of what may be
    # filled
    missing_value_report: Optional[MissingValueReport] = None
    # metadata of the user's sources and of the target used as a source
    sources_metadata: Optional[list[SourceMetadata]] = []
    # dataset characteristics profile of the target
    dataset_profile: Optional[DatasetProfile] = None

    # subgraph inputs (key-match passthrough to PipelineBuilderState)
    target_dataset_uri: Optional[str] = None
    target_s3_uri: Optional[str] = None
    # initial running base dataset for step merging; the sampler sets
    # this to target_s3_uri
    merged_dataset_uri: Optional[str] = None
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    user_context: Optional[str] = None
    # compact JSON rows of the sampled target, for the planner prompt
    sample_json: Optional[str] = None

    # subgraph outputs (key-match writeback from PipelineBuilderState)
    plan: Optional[EnrichedPlan] = None
    # the plan as the user reviewed it, for the step titles of the result
    # summary
    user_plan: Optional[UserPlan] = None
    step_statuses: Annotated[list[StepStatus], merge_step_statuses] = []
    result_dataset_uri: Optional[str] = None
    error: Optional[GraphError] = None
    gate_counts: dict[str, int] = {}

    # recovered values dropped before reaching the output, written by
    # step_dispatcher (via the subgraph) and confidence_scorer
    uncommitted_fills: Annotated[list[UncommittedFills], operator.add] = []

    # postprocess outputs
    scoring_result: Optional[ScoringResult] = None
    # the result summary as markdown, written by result_translator
    text_summary_md: Optional[str] = None
    final_response: Optional[RunResult] = None

    @field_validator('local_raw_dataset_uri')
    @classmethod
    def must_be_tmp_parquet(
        cls, local_raw_dataset_uri: Optional[str]
    ) -> Optional[str]:
        if local_raw_dataset_uri is None:
            return None
        path = Path(local_raw_dataset_uri)
        if not path.as_posix().startswith('/tmp/'):
            raise ValueError('file must live under /tmp')
        if path.suffix.lower() != '.parquet':
            raise ValueError(
                f'{local_raw_dataset_uri} does not end in .parquet'
            )
        return local_raw_dataset_uri
