"""LLM-facing tools the engineer uses to read the operator library."""

import inspect
import logging
from collections.abc import Callable
from pathlib import Path

from langchain_core.tools import tool

from solantis_operators.shared.library_search import (
    find_operator_functions,
    list_operator_function_names,
)

log = logging.getLogger('solantis.graph')

# the most characters of source returned per call; the largest operator
# function today, extract, has 5,960
MAX_SOURCE_CHARS = 8000


def _write_function_source(function: Callable) -> str:
    """Write one function's location and full source for the engineer.

    Args:
        function: An operator function, e.g. build_fill_mask.

    Returns:
        The function's source code, headed by its file from the library
        on and the line where it starts, e.g.
            # solantis_operators/shared/fill_mask.py, line 7
            def build_fill_mask(
                ...
    """
    source_lines, first_line = inspect.getsourcelines(function)
    file_parts = Path(inspect.getsourcefile(function) or '').parts
    # the path from the library folder on, e.g.
    # solantis_operators/shared/fill_mask.py
    library_path = Path(*file_parts[file_parts.index('solantis_operators') :])
    return f'# {library_path}, line {first_line}\n' + ''.join(source_lines)


# returns the full source code of one operator function, with its file and
# first line, for the engineer to read during an operator fix
@tool
def read_operator_source(function_name: str) -> str:
    """Read the full source code of one operator function or a helper it calls.

    Use it during an operator fix to understand the code of a function
    the error trace names. The source shows where in the code the error
    happens and why it happens.

    Args:
        function_name: The exact name of the function to read, either
            the operator function that failed or a helper it calls,
            e.g. extract or its helper _extract_values_from_pages.

    Returns:
        The function's source code, headed by the file and line where
        it starts. Example:
            # solantis_operators/shared/fill_mask.py, line 7
            def build_fill_mask(target, values_by_key, key_columns,
                                target_columns):
                ...
        When no operator function has that name, it returns the names
        of all functions in the operator library, helpers included, so
        you can call the tool again with the right name.
    """
    functions = find_operator_functions(function_name)
    if not functions:
        names = ', '.join(list_operator_function_names())
        return (
            f'No operator function is named {function_name!r}. The '
            f'functions in the operator library are {names}.'
        )

    # a name defined in two modules returns both functions
    sources = '\n\n'.join(
        _write_function_source(function) for function in functions
    )
    if len(sources) > MAX_SOURCE_CHARS:
        sources = sources[:MAX_SOURCE_CHARS] + '\n...[rest of the source cut]'
    log.info(
        '🛠️  [engineer] read_operator_source %s (%d chars)',
        function_name,
        len(sources),
    )
    return sources
