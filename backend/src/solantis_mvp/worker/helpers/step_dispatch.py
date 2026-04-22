"""Helpers for the step dispatcher node."""

from solantis_mvp.worker.schemas.imputation_plan import ImputationStep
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


def find_ready_steps(state: ImputationCoreState) -> list[ImputationStep]:
    """Return all plan steps that are ready to run.

    A step is ready when its status is pending and every step it
    depends on has completed.

    Args:
        state: Current ImputationCoreState with the approved plan and
            step_statuses populated.

    Returns:
        A list of ImputationStep entries ready for dispatch. Empty if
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
    ready_steps: list[ImputationStep] = []
    for step in state.plan.steps:
        step_status = get_status(state, step.step_id)
        # skip steps that have already started, completed, or failed
        if step_status.status != 'pending':
            continue
        # dispatch this step only when all of its dependencies completed
        if all(dep_id in completed_ids for dep_id in step.depends_on):
            ready_steps.append(step)
    return ready_steps


def resolve_input_uri(
    step: ImputationStep,
    state: ImputationCoreState,
) -> str:
    """Return the dataset uri this step should read from.

    A step with no dependencies reads the initial target dataset.
    A step with a single dependency reads the output produced by that
    upstream step.

    Args:
        step: The ImputationStep whose input uri is being resolved.
            Expected to be a ready step (pending with dependencies
            satisfied), as returned by find_ready_steps.
        state: Current ImputationCoreState with target_s3_uri and
            populated step_statuses.

    Returns:
        The dataset uri the step should use as its input (always an
        s3:// URI so both the graph worker and the notebook worker
        can resolve it).

    Raises:
        ValueError: If target_s3_uri is missing on state for a
            dependency-free step, or if a dependency step has no
            output_dataset_uri recorded yet.
        NotImplementedError: If the step depends on more than one
            upstream step — the planner currently only produces
            single-dependency steps and merging multiple upstream
            outputs is not yet supported.
    """
    # steps with no dependencies read the original target dataset —
    # use the s3:// URI so the notebook worker can resolve it
    if not step.depends_on:
        if state.target_s3_uri is None:
            raise ValueError(
                'target_s3_uri is not set — cannot resolve input uri '
                f'for step {step.step_id!r}'
            )
        return state.target_s3_uri

    # TODO: this only handles a single dependency — when the planner
    # starts producing steps with multiple upstream dependencies, the
    # outputs of those upstream steps must be merged into a single
    # dataset written to a fresh uri, and that merged uri returned here
    if len(step.depends_on) > 1:
        raise NotImplementedError(
            f'step {step.step_id!r} depends on {len(step.depends_on)} '
            'upstream steps; multi-dependency input resolution is not '
            'yet implemented'
        )

    dep_id = step.depends_on[0]
    dep_status = get_status(state, dep_id)
    if dep_status.output_dataset_uri is None:
        raise ValueError(
            f'dependency {dep_id!r} has no output_dataset_uri yet — '
            f'cannot resolve input uri for step {step.step_id!r}'
        )
    return dep_status.output_dataset_uri
