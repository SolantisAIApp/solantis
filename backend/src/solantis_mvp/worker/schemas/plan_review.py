"""What the plan review page shows and the facts code computes for it."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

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


# ---------------------------------------------------------------------------
# Plan presentation draft
# ---------------------------------------------------------------------------


class StepDraft(BaseModel):
    """The text of one fill step in the user-facing plan."""

    # matches the draft to the plan's step and its facts
    step_id: str
    # the one line shown for the step before the user expands it
    step_title: str
    # the Rows filled field of the step details, shown only when set
    rows_filled: Optional[str] = None
    # the Step rule field of the step details
    step_rule: str
    # the Step strategy field of the step details
    step_strategy: str
    # the Waits for field of the step details, shown only when set
    waits_for: Optional[str] = None


class SourceDescription(BaseModel):
    """One sentence on one source of the plan, under Sources used."""

    # matches the sentence to the source in the plan facts
    source_name: str
    description: str


class ColumnReason(BaseModel):
    """Why the values of one column stay empty, in the user's words."""

    # matches the reason to the column in the plan facts' left_empty
    column: str
    reason: str


class PlanPresentationDraft(BaseModel):
    """The text of the user-facing plan, as the translator writes it."""

    # --- Summary: the sentences the user reads first, one per line
    summary: list[str] = Field(
        description=(
            '2 to 4 sentences, one statement each, in this order. Two '
            'sentences when every missing value gets filled, up to four when '
            'values stay empty. Read the plan as a whole to fill them, since '
            'any of its fields can hold what a sentence needs.\n\n'
            "Sentence 1: how many of the missing values in the user's "
            'dataset get filled. The plan facts hold the numbers in '
            'filled_total and missing_total.\n\n'
            'Sentence 2: how the values get filled and from where. Name the '
            "strategies and the sources. The plan's steps hold the strategy "
            "and source_handle of each step, and the plan facts' sources "
            'hold the source_name to use for each handle.\n\n'
            'Sentence 3, add only when values stay empty: how many values '
            'stay empty and in which columns. The plan facts hold them in '
            'left_empty_total and left_empty.\n\n'
            'Sentence 4, add only when values stay empty: why these values '
            'cannot be filled, in one sentence that covers the main reasons. '
            "The plan facts' left_empty entries hold the reason per column "
            "in planner_reason, and the plan's missing_value_summary and "
            'data_understanding hold the reasons across the whole dataset.'
            '\n\n'
            'The user skims this, so every sentence must be short, concrete '
            'and new. Repeat nothing between sentences, name no step numbers, '
            'and leave the detail to the fields below.'
        )
    )

    # --- Fill strategy: the sentence above the steps, then the steps
    fill_strategy_summary: str
    fill_steps: list[StepDraft]

    # --- Data understanding: one paragraph per heading, notes only when set
    target_understanding: str
    sources_provided: str
    source_descriptions: list[SourceDescription]
    notes: Optional[str] = None

    # --- Left empty: both set only when values stay empty after all steps
    left_empty_explanations: Optional[list[str]] = None
    left_empty_reasons: Optional[list[ColumnReason]] = None
