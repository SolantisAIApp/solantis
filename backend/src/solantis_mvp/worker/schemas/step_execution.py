"""Schemas for per-step execution state in the imputation core subgraph."""

from typing import Literal, Optional

from pydantic import BaseModel

from solantis_mvp.worker.schemas.imputation_plan import ImputationStep


class StepStatus(BaseModel):
    """Execution status tracker for a single plan step."""

    step_id: str
    status: Literal['pending', 'in_progress', 'completed', 'failed']
    output_dataset_uri: Optional[str] = None
    attempts: int = 0
    error_details: Optional[str] = None


class TemplateAttempt(BaseModel):
    """Feedback and resolution from a template attempt."""

    feedback: str
    resolution: str


class CodeAttempt(BaseModel):
    """Error and fix applied from a code attempt."""

    error: str
    fix_applied: str


class StepWorkerState(BaseModel):
    """Working state for one plan step as it moves through the worker
    pipeline.
    """

    step: ImputationStep
    notebook_uri: Optional[str] = None
    notebook_status: Literal['draft', 'ready', 'done'] = 'draft'
    template_attempts: list[TemplateAttempt] = []
    code_attempts: list[CodeAttempt] = []
    code_review_feedback: Optional[str] = None
