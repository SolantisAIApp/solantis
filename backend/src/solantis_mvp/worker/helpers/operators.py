"""Tell which operator a recovery step runs."""

from solantis_mvp.worker.schemas.recovery_plan import StepUnion


def find_operator(step: StepUnion) -> str | None:
    """Find the operator a step runs.

    Args:
        step: The step to check.

    Returns:
        The name of the operator whose spec the step has, e.g.
        'web_lookup', or None for a step the engineer writes code for.
    """
    if step.web_lookup is not None:
        return 'web_lookup'
    return None


def is_operator_step(step: StepUnion) -> bool:
    """Tell whether a step runs an operator.

    Args:
        step: The step to check.

    Returns:
        True when the step has an operator spec, False otherwise.
    """
    return find_operator(step) is not None
