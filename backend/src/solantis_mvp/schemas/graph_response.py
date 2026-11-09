"""What a run's Celery task returns to the API: a gate or the run's result."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, model_validator

# what a gate wants to know from the user
# - plan_approval: whether to run the plan, before any step runs
# - planning_question: how to go on when the planner can't use the user's
#   initial requirements, plan review feedback or result review feedback
# - result_review: whether the result is right, after the run
GateKind = Literal['plan_approval', 'planning_question', 'result_review']

# all possible input types
GateInputType = Literal[
    'review_decision', 'select', 'text', 'textarea', 'boolean', 'number'
]


class GateField(BaseModel):
    """One answer a gate asks the user for."""

    id: str  # key of this answer in GateReply.values
    type: GateInputType
    label: str
    options: Optional[list[str]] = None  # the choices for a select
    required: bool = False
    default: Optional[Any] = None  # the suggested answer
    placeholder: Optional[str] = None  # an example answer, text fields only
    note: Optional[str] = None  # optional: why we need this answer


class HumanGatePayload(BaseModel):
    """What a gate node asks the user."""

    gate_kind: GateKind
    # '{run_id}:{gate_kind}:{n}', n counts this kind's gates in the run from 1
    interrupt_id: str
    message: str  # the overall question: what happened, what we need
    fields: Optional[list[GateField]] = None  # the answers we ask for
    data: Optional[dict[str, Any]] = None  # context we show, e.g. the plan


class RunResult(BaseModel):
    """Graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) and the result
      dataset download URLs to the frontend
    """

    # user-facing
    preview: Optional[Dict[str, Any]] = None
    text_summary_md: Optional[str] = None
    run_stats: Optional[Dict[str, Any]] = None
    errors: Optional[List[Dict[str, Any]]] = None
    # presigned HTTPS download URLs for the result parquet + CSV files;
    # expire per worker config
    result_parquet_url: Optional[str] = None
    result_csv_url: Optional[str] = None


class GraphResponse(BaseModel):
    """What a run's Celery task returns: a gate when the run pauses, or
    the run's result when it ends."""

    run_id: str
    gate: Optional[HumanGatePayload] = None  # set when the run pauses
    final_response: Optional[RunResult] = None  # set when the run ends

    @model_validator(mode='after')
    def check_one_outcome(self) -> 'GraphResponse':
        """Check exactly one of gate and final_response is set.

        Returns:
            The response itself, unchanged.

        Raises:
            ValueError: If both or neither are set.
        """
        if self.gate is not None and self.final_response is not None:
            raise ValueError(
                'the response has both a gate and a final_response'
            )
        if self.gate is None and self.final_response is None:
            raise ValueError(
                'the response has neither a gate nor a final_response'
            )
        return self
