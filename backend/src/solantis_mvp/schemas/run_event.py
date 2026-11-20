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
    # the same few rows of the dataset as filled so far, sent when execution
    # starts and again after each finished step is merged into the dataset
    'dataset_preview',
]


class RunEvent(BaseModel):
    """One progress update of a run."""

    model_config = ConfigDict(extra='forbid')

    type: RunEventType
    node: str  # the graph node that sent it, e.g. 'planner'
    data: dict[str, Any]  # what to show, its shape depends on type
