"""Schemas for per-step execution state in the imputation core subgraph."""

from typing import Literal, Optional

from pydantic import BaseModel

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import ImputationStep
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata


class StepStatus(BaseModel):
    """Execution status tracker for a single plan step."""

    step_id: str
    status: Literal['pending', 'in_progress', 'completed', 'failed']
    output_dataset_uri: Optional[str] = None
    attempts: int = 0
    error_details: Optional[str] = None
    # TODO: dev only — surface the per-step notebook path to
    # inspect them in graph output during development.
    notebook_uri: Optional[str] = None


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


class TemplateAttempt(BaseModel):
    """Feedback and resolution from a template attempt."""

    feedback: str
    resolution: str


class CodeAttempt(BaseModel):
    """Error and fix applied from a code attempt."""

    error: str
    cell_index: int
    # populated by coding_engineer on re-entry after executor failure —
    # diff of cells changed during correction. Used by code_reviewer
    # node post-MVP to give targeted feedback. Not used in MVP.
    cell_diff: Optional[str] = None


class StepWorkerState(BaseModel):
    """Working state for one plan step as it moves through the worker
    pipeline.
    """

    step: ImputationStep
    dataset_profile: Optional[DatasetProfile] = None
    notebook_uri: Optional[str] = None
    notebook_status: Literal['draft', 'ready', 'done'] = 'draft'
    template_attempts: list[TemplateAttempt] = []
    code_attempts: list[CodeAttempt] = []
    sources_metadata: list[SourceMetadata] = []
    code_review_feedback: Optional[str] = None
