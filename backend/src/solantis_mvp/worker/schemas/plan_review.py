"""What the plan review page shows and the facts code computes for it."""

from typing import Literal, Optional

from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Plan facts
# ---------------------------------------------------------------------------


class StepColumnFacts(BaseModel):
    """One column a step fills."""

    column: str
    # values of the column still missing when this step runs
    missing_before: int
    # values of the column this step fills
    filled: int


class StepFacts(BaseModel):
    """One step of the plan, numbered in plan order."""

    step_id: str
    step_number: int
    # step numbers this step runs after, from its depends_on; [] for every
    # step that waits for none
    waits_for_steps: list[int]
    columns_filled: list[StepColumnFacts]


class ColumnFacts(BaseModel):
    """One column with missing values, over the whole plan."""

    column: str
    missing: int
    filled: int
    left_empty: int


class LeftEmptyFacts(BaseModel):
    """The values of one column that stay empty, and why."""

    column: str
    count: int
    # the last step that fills the column, None when no step fills it
    from_step: Optional[str]
    planner_reason: str


class SourceFacts(BaseModel):
    """One place values come from, used by the plan or not."""

    # the name the frontend shows for the source, e.g. "supplier_catalog.csv",
    # "your target dataset" or "the web"
    source_name: str
    # what the plan calls it in source_handle, never shown to the user
    handle: str
    kind: Literal['target', 'file', 'web']
    used: bool
    used_by_steps: list[int]
    # the profiler's description of an uploaded file
    description: Optional[str]


class PlanFacts(BaseModel):
    """Every number and name the plan review page needs, from the plan."""

    missing_total: int
    filled_total: int
    left_empty_total: int
    columns: list[ColumnFacts]
    steps: list[StepFacts]
    left_empty: list[LeftEmptyFacts]
    sources: list[SourceFacts]
