"""Helpers for the step dispatcher node."""

from typing import Literal

import polars as pl

from solantis_mvp.worker.schemas.imputation_plan import StepUnion
from solantis_mvp.worker.schemas.state import ImputationCoreState
from solantis_mvp.worker.schemas.step_execution import StepStatus


def get_status(
    state: ImputationCoreState,
    step_id: str,
) -> StepStatus:
    """Return the status entry for the given step id.

    Args:
        state: Current ImputationCoreState carrying the step_statuses
            list.
        step_id: Identifier of the step whose status is being fetched.

    Returns:
        The StepStatus with a matching step_id.

    Raises:
        KeyError: If no status entry exists for the given step_id.
    """
    for step_status in state.step_statuses:
        if step_status.step_id == step_id:
            return step_status
    raise KeyError(f'no step status found for step_id={step_id!r}')


def find_ready_steps(state: ImputationCoreState) -> list[StepUnion]:
    """Return all plan steps that are ready to run.

    A step is ready when its status is pending and every step it
    depends on has completed.

    Args:
        state: Current ImputationCoreState with the approved plan and
            step_statuses populated.

    Returns:
        A list of StepUnion entries ready for dispatch. Empty if
        no plan is set or no step currently satisfies the readiness
        conditions.
    """
    if state.plan is None:
        return []
    # collect ids of all steps that have already completed — a step is
    # only considered ready when every id in its depends_on is in here
    completed_ids = {
        step_status.step_id
        for step_status in state.step_statuses
        if step_status.status == 'completed'
    }
    ready_steps: list[StepUnion] = []
    for step in state.plan.steps:
        step_status = get_status(state, step.step_id)
        # skip steps that have already started, completed, or failed
        if step_status.status != 'pending':
            continue
        # dispatch this step only when all of its dependencies completed
        if all(dep_id in completed_ids for dep_id in step.depends_on):
            ready_steps.append(step)
    return ready_steps


def merge_step_output(
    base_s3_uri: str,
    step: StepUnion,
    step_output_s3_uri: str,
    run_id: str,
    user_id: str,
    graph_mode: Literal['sample', 'full'],
    bucket: str,
) -> str:
    """Merge a step's target_columns into the running base dataset.

    Reads base + step output from S3, replaces base's target_columns
    with step output's via a 1:1 left join on solantis_id, writes
    the merged result to a fresh S3 key, returns the new URI.

    Args:
        base_s3_uri: Current running base dataset URI.
        step: The completed step whose output is being merged.
        step_output_s3_uri: URI of the step's output dataset.
        run_id, user_id, graph_mode, bucket: S3 namespacing.

    Returns:
        S3 URI of the new merged base.

    Raises:
        ValueError: On merge invariant violation (row-count mismatch,
            missing target columns, duplicate solantis_id).
    """
    # polars reads s3:// URIs natively via object_store
    base = pl.read_parquet(base_s3_uri)
    step_output = pl.read_parquet(step_output_s3_uri)

    # row count must match for a 1:1 join on solantis_id
    if base.height != step_output.height:
        raise ValueError(
            f'merge invariant violated: base has {base.height} rows, '
            f'step {step.step_id!r} output has {step_output.height}'
        )

    # step output must carry every column the step is responsible for
    missing_cols = set(step.target_columns) - set(step_output.columns)
    if missing_cols:
        raise ValueError(
            f'step {step.step_id!r} output is missing target columns: '
            f'{sorted(missing_cols)}'
        )

    # replace base's target_columns with step output's via drop+join;
    # validate='1:1' raises on duplicate solantis_id on either side
    merged = (
        base.drop(step.target_columns)
        .join(
            step_output.select(['solantis_id', *step.target_columns]),
            on='solantis_id',
            how='left',
            validate='1:1',
        )
        .select(base.columns)
    )  # restore base's column order

    # fresh S3 key per step, partitioned by run_id and graph_mode
    new_s3_uri = (
        f's3://{bucket}/{user_id}/{run_id}/{graph_mode}/'
        f'intermediary/merged_{step.step_id}.parquet'
    )
    merged.write_parquet(new_s3_uri)
    return new_s3_uri
