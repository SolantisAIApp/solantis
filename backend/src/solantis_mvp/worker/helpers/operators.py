"""Tell which operator a recovery step runs and describe its parts."""

import inspect
from collections.abc import Callable

from solantis_mvp.worker.schemas.plan import EnrichedStep
from solantis_operators.shared import build_fill_mask, fill
from solantis_operators.web_lookup import extract, fetch


def find_operator(step: EnrichedStep) -> str | None:
    """Find the operator a step runs.

    Args:
        step: The step to check.

    Returns:
        The name of the operator whose spec the step has, e.g.
        'web_lookup', or None for a step the engineer writes code for.
    """
    if step.web_lookup_spec is not None:
        return 'web_lookup'
    return None


def is_operator_step(step: EnrichedStep) -> bool:
    """Tell whether a step runs an operator.

    Args:
        step: The step to check.

    Returns:
        True when the step has an operator spec, False otherwise.
    """
    return find_operator(step) is not None


def _find_operator_functions(operator: str) -> list[Callable]:
    """Find the functions an operator notebook calls.

    Args:
        operator: The operator, e.g. 'web_lookup'.

    Returns:
        The operator functions in call order, e.g. for a web lookup
        [fetch, extract, build_fill_mask, fill].
    """
    if operator == 'web_lookup':
        return [fetch, extract, build_fill_mask, fill]
    raise ValueError(f'unknown operator {operator!r}')


def write_operator_functions_text(operator: str) -> str:
    """Describe the functions an operator notebook calls, for a prompt.

    Args:
        operator: The operator, e.g. 'web_lookup'.

    Returns:
        One line per function in call order, with the first paragraph
        of its docstring, e.g.
            - fetch: Fetch the web pages that hold the missing target
              column values.
            - extract: Find the missing values for each key value in the
              fetched pages.
    """
    lines = []
    for function in _find_operator_functions(operator):
        # the docstring's first paragraph says what the function does
        summary = (inspect.getdoc(function) or '').split('\n\n')[0]
        lines.append(f'- {function.__name__}: {" ".join(summary.split())}')
    return '\n'.join(lines)


def write_operator_parameters_text(operator: str) -> str:
    """Describe what each operator parameter means, for a prompt.

    Args:
        operator: The operator, e.g. 'web_lookup'.

    Returns:
        One line per operator parameter, in notebook order, with what
        its value is, e.g.
            - TARGET_COLUMNS: The columns this step fills. Must never be
              edited.
            - KEY_COLUMNS: The target columns whose values identify what
              fetch looks up for each row, ...
    """
    if operator == 'web_lookup':
        meanings = {
            'TARGET_COLUMNS': (
                'The columns this step fills. Must never be edited.'
            ),
            'KEY_COLUMNS': (
                'The target columns whose values identify what fetch looks '
                "up for each row, e.g. ['isbn'] to look up each book by its "
                'ISBN. Rows with the same key value share one lookup. A row '
                'whose key columns are empty cannot be looked up.'
            ),
            'SOURCE_TYPE': (
                'The kind of web source fetch reads. "search" runs a web '
                'search per key value and reads the top results. "page" '
                'opens a web page, one per key value when REQUEST_TEMPLATE '
                'holds key columns in braces, or one fixed page for all key '
                'values. "api" calls a web API that answers with structured '
                'data.'
            ),
            'REQUEST_TEMPLATE': (
                'The search query or URL fetch sends per key value. Key '
                "column names in braces are replaced with each row's key "
                'value, e.g. "{isbn} book publisher" becomes "9780553293357 '
                'book publisher". Every name in braces is a key column.'
            ),
            'EXTRACT_INSTRUCTIONS': (
                'What extract reads from the fetched pages, one instruction '
                'per target column, e.g. {"publisher": "The book\'s '
                'publisher, name only, e.g. Bantam"}. Each instruction names '
                'the value and the format to write it in, matching the '
                "column's existing values."
            ),
            'SOURCE_HANDLE': (
                'Where the values come from, recorded with each filled '
                'cell. Must never be edited.'
            ),
        }
    else:
        raise ValueError(f'unknown operator {operator!r}')
    return '\n'.join(
        f'- {name}: {meaning}' for name, meaning in meanings.items()
    )
