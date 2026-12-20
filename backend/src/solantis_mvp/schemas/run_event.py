"""A progress update of a run, written by the worker and read by the API."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

RunEventType = Literal[
    # a tool call of the planner agent started
    'planner_activity',
    # one sentence of the planner agent's thinking
    'planner_reasoning',
    # the plan as far as the planner agent has written it
    'plan_draft',
    # the plan translator started on the finished plan
    'plan_translating',
    # all steps of the plan with their current status, sent each time
    # step_dispatcher runs, when steps start and when they finish
    'step_statuses',
    # the same few rows of the user's dataset, as filled so far, sent before
    # the first step and after each step's values are merged
    'dataset_preview',
]


class PlannerActivityData(BaseModel):
    """One line saying what the planner agent is doing."""

    model_config = ConfigDict(extra='forbid')

    text: str


class PlannerReasoningData(BaseModel):
    """One sentence of the planner agent's thinking."""

    model_config = ConfigDict(extra='forbid')

    text: str


class PlanDraftStep(BaseModel):
    """One step of a plan being written."""

    model_config = ConfigDict(extra='forbid')

    columns: list[str]
    label: str | None


class PlanDraftData(BaseModel):
    """The plan as far as the planner agent has written it."""

    model_config = ConfigDict(extra='forbid')

    attempt: int
    summary_field: str | None
    steps: list[PlanDraftStep]


class PlanTranslatingData(BaseModel):
    """The plan translator started on the finished plan."""

    model_config = ConfigDict(extra='forbid')


class StepStatusData(BaseModel):
    """One step of the plan with its current status."""

    model_config = ConfigDict(extra='forbid')

    step_number: int
    title: str
    status: Literal['pending', 'in_progress', 'completed', 'failed']
    target_columns: list[str]
    # the cells the plan expects the step to fill
    cells_to_fill: int
    # the cells the merge put into the dataset; None until merged
    cells_filled: int | None


class StepStatusesData(BaseModel):
    """All steps of the plan with their current status."""

    model_config = ConfigDict(extra='forbid')

    steps: list[StepStatusData]


class DatasetPreviewRow(BaseModel):
    """One row of the dataset preview."""

    model_config = ConfigDict(extra='forbid')

    # the row's position in the user's file, counted from 1
    row_number: int
    # the row's values in the preview's columns; None for a missing cell
    values: list[str | None]


class DatasetPreviewData(BaseModel):
    """The few rows of the user's dataset the execution progress page shows."""

    model_config = ConfigDict(extra='forbid')

    columns: list[str]
    rows: list[DatasetPreviewRow]


RUN_EVENT_DATA_MODELS: dict[RunEventType, type[BaseModel]] = {
    'planner_activity': PlannerActivityData,
    'planner_reasoning': PlannerReasoningData,
    'plan_draft': PlanDraftData,
    'plan_translating': PlanTranslatingData,
    'step_statuses': StepStatusesData,
    'dataset_preview': DatasetPreviewData,
}


class RunEvent(BaseModel):
    """One progress update of a run."""

    model_config = ConfigDict(extra='forbid')

    type: RunEventType
    node: str  # the graph node that sent it, e.g. 'planner'
    data: dict[str, Any]  # what to show, its shape depends on type
