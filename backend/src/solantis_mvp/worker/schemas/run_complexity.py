"""How complex a run's dataset and its plan are, for planning targets."""

from pydantic import BaseModel


class DatasetComplexity(BaseModel):
    """What the dataset asks for, known before planning."""

    # the columns with at least one missing cell
    columns_to_fill: int
    missing_cells: int
    # the source files the user provided
    sources: int
    # True when the planner agent sees sample rows, not every row
    above_sampling_threshold: bool


class PlanComplexity(BaseModel):
    """What the plan the planner agent made does."""

    # the strategies its steps use, sorted, e.g. ['source_join',
    # 'target_lookup']
    fill_strategies: list[str]
    needs_web: bool
    # the steps that depend on another step
    dependent_steps: int
    # the web requests its web lookup steps send, as their checks count them
    web_requests: int


class RunComplexity(BaseModel):
    """How complex a run's dataset and its plan are."""

    dataset: DatasetComplexity
    plan: PlanComplexity
