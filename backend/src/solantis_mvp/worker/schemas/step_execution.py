"""Schemas for per-step execution state in the pipeline builder subgraph."""

from typing import Literal, Optional

from pydantic import BaseModel

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.plan import EnrichedStep, WebLimit
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata


class StepStatus(BaseModel):
    """Execution status tracker for a single plan step."""

    step_id: str
    status: Literal['pending', 'in_progress', 'completed', 'failed']
    output_dataset_uri: Optional[str] = None
    error_details: Optional[str] = None
    notebook_uri: Optional[str] = None
    # how many cells the merge put into the dataset; None until merged
    cells_filled: Optional[int] = None
    # the empty cells a web lookup step skipped at a web limit, as its own
    # code counted them while it ran, and which limit; 0 and None for a
    # step that reached none
    cells_over_limit: int = 0
    limit: Optional[WebLimit] = None


def merge_step_statuses(
    existing: list[StepStatus],
    updates: list[StepStatus],
) -> list[StepStatus]:
    """Reducer: merge partial StepStatus updates into one list by step_id.

    Args:
        existing: list[StepStatus] — current full list of step statuses.
        updates: list[StepStatus] — delta of updated step statuses from
        one graph step.

    Returns:
        list[StepStatus] — same type as inputs; length equals the number
        of distinct step_id values after upserting updates into existing
        (same step_id → value from updates wins).
    """
    # build a lookup keyed by step_id so updates can be matched to the
    # corresponding existing entry in a single pass
    merged: dict[str, StepStatus] = {
        status.step_id: status for status in existing
    }
    # for each incoming update, either overwrite the matching existing
    # entry or insert a brand new one — the key used is its step_id
    for status in updates:
        merged[status.step_id] = status
    # return the merged statuses in insertion order (existing first,
    # then any newly appended step_ids from updates)
    return list(merged.values())


class CodeAttempt(BaseModel):
    """Error and fix applied from a code attempt."""

    error: str
    cell_index: int
    # populated by engineer on re-entry after operator_executor failure —
    # diff of cells changed during correction. Used by code_reviewer
    # node post-MVP to give targeted feedback. Not used in MVP.
    cell_diff: Optional[str] = None


class StepWorkerState(BaseModel):
    """Working state for one plan step as it moves through the worker
    pipeline.
    """

    step: EnrichedStep
    run_id: str
    user_id: str
    dataset_profile: Optional[DatasetProfile] = None
    notebook_uri: Optional[str] = None
    code_attempts: list[CodeAttempt] = []
    sources_metadata: list[SourceMetadata] = []
    code_review_feedback: Optional[str] = None
