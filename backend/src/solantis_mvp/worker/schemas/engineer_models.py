"""Schemas for engineer-node structured outputs."""

from pydantic import BaseModel, Field


class ReuseDecision(BaseModel):
    """Final decision on whether the validation code cell already in
    the notebook satisfies the validation criteria you were given.

    Call this exactly once as your last action.

    If the existing validation code already satisfies the criteria,
    call this directly with adapted=False — no other tool calls are
    needed. If the existing code does not satisfy the criteria, call
    modify_notebook_cell with corrected code first, then call this
    with adapted=True. Any successful modify_notebook_cell call
    counts as an edit and must be reported as adapted=True.
    """

    adapted: bool = Field(
        description=(
            'False if the validation code cell in the notebook is '
            'left unchanged. True if you called modify_notebook_cell '
            'to update it.'
        )
    )
    rationale: str = Field(
        description=(
            'One or two sentences explaining the decision. For '
            'adapted=False: why the existing code still satisfies the '
            'validation criteria. For adapted=True: what changed in '
            'the code and why.'
        )
    )
