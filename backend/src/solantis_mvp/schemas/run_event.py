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
    # the translator started on the finished plan
    'plan_translating',
    # all steps of the plan with their current status, sent each time
    # step_dispatcher runs, when steps start and when they finish
    'step_statuses',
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
    """The translator started on the finished plan."""

    model_config = ConfigDict(extra='forbid')


class StepStatusData(BaseModel):
    """One step of the plan with its current status."""

    model_config = ConfigDict(extra='forbid')

    step_number: int
    title: str
    status: Literal['pending', 'in_progress', 'completed', 'failed']


class StepStatusesData(BaseModel):
    """All steps of the plan with their current status."""

    model_config = ConfigDict(extra='forbid')

    steps: list[StepStatusData]


RUN_EVENT_DATA_MODELS: dict[RunEventType, type[BaseModel]] = {
    'planner_activity': PlannerActivityData,
    'planner_reasoning': PlannerReasoningData,
    'plan_draft': PlanDraftData,
    'plan_translating': PlanTranslatingData,
    'step_statuses': StepStatusesData,
}


class RunEvent(BaseModel):
    """One progress update of a run."""

    model_config = ConfigDict(extra='forbid')

    type: RunEventType
    node: str  # the graph node that sent it, e.g. 'planner'
    data: dict[str, Any]  # what to show, its shape depends on type
