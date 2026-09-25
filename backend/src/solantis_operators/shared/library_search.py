"""Search the operator library for its functions by name."""

import functools
import importlib
import inspect
import pkgutil
from collections.abc import Callable

import solantis_operators

# modules with the library's own tooling, left out of the index so a
# search only finds operator code
TOOLING_MODULES = (
    'solantis_operators.shared.library_search',
    'solantis_operators.shared.local_fix',
)


# a lookup table like a book's index: the library is scanned once, on
# first use, and cached, so every later search is an instant lookup
@functools.cache
def _index_operator_functions() -> dict[str, list[Callable]]:
    """Build a lookup table from name to function for the operator library.

    Returns:
        The functions per name, built once per process; a name defined
        in two modules lists both, e.g.
            {'fetch': [fetch], '_fetch': [_fetch], 'fill': [fill], ...}
    """
    index: dict[str, list[Callable]] = {}
    # every module of the library, e.g. solantis_operators.web_lookup.fetch
    for module_info in pkgutil.walk_packages(
        solantis_operators.__path__, 'solantis_operators.'
    ):
        if module_info.name in TOOLING_MODULES:
            continue
        module = importlib.import_module(module_info.name)
        # only the functions this module defines; the ones it imports are
        # indexed under the module that defines them
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ == module.__name__:
                index.setdefault(name, []).append(function)
    return index


def find_operator_functions(name: str) -> list[Callable]:
    """Find the operator functions with a given name.

    Args:
        name: The function's exact name, e.g. 'build_fill_mask'.

    Returns:
        The functions of the operator library with that name, usually
        one; empty when no operator function has it.
    """
    return _index_operator_functions().get(name, [])


def list_operator_function_names() -> list[str]:
    """List the names of all functions of the operator library.

    Returns:
        The names in alphabetical order, private helpers included, e.g.
        ['_cast_to_column', '_fetch', ..., 'extract', 'fetch', 'fill'].
    """
    return sorted(_index_operator_functions())
