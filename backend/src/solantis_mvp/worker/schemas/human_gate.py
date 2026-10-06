"""What a gate asks the user while the run is paused, and their answer."""

from typing import Any, Literal, Optional

from pydantic import BaseModel

# what a gate wants to know from the user
GateKind = Literal['plan_approval', 'planning_question', 'result_review']

# all possible input types; not all are used yet
GateInputType = Literal[
    'review_decision', 'select', 'text', 'textarea', 'boolean', 'number'
]


class GateField(BaseModel):
    """One answer a gate asks the user for."""

    id: str  # key of this answer in GateReply.values
    type: GateInputType
    label: str  # the question this answer is for
    options: Optional[list[str]] = None  # the choices for a select
    required: bool = False
    default: Optional[Any] = None  # the suggested answer
    placeholder: Optional[str] = None  # an example answer, text fields only
    help: Optional[str] = None  # optional: why we need this answer


class HumanGatePayload(BaseModel):
    """What a gate node asks the user; passed to interrupt()."""

    gate_kind: GateKind
    # '{run_id}:{gate_kind}:{n}', n counts this kind's gates in the run from 1
    interrupt_id: str
    message: str  # the overall question: what happened, what we need
    fields: Optional[list[GateField]] = None  # the answers we ask for
    data: Optional[dict[str, Any]] = None  # context we show, e.g. the plan


class GateReply(BaseModel):
    """The user's answer to a gate, passed to the graph on resume."""

    interrupt_id: str  # the gate this answers
    values: dict[str, Any]  # the answers, keyed by GateField.id


class ReviewAnswer(BaseModel):
    """The values of a reply to a gate that asks for a review_decision."""

    decision: Literal['approve', 'revise']
