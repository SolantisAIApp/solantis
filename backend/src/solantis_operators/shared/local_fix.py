"""Use an engineer's fixed copy of an operator function in a notebook."""

import difflib
import inspect
import sys
import types
from collections.abc import Callable

from solantis_operators.shared.library_search import (
    find_operator_functions,
    list_operator_function_names,
)

# the fixed copy now in use for each original function in this run, so a
# second fix of the same function replaces the first
_fixes_in_use: dict[Callable, Callable] = {}


def _rebuild_in_module(
    fixed_function: Callable, module_names: dict
) -> Callable:
    """Make a fixed function look up names in the original's module.

    Args:
        fixed_function: The engineer's fixed copy, defined in a notebook
            cell, e.g. _extract_values_from_pages.
        module_names: The names of the module that defines the original,
            as loaded in the notebook, e.g. extract.py's MAX_PAGE_READS
            and _create_extract_task.

    Returns:
        A function running the fixed copy's code that looks up every
        name it uses in the original's module instead of the notebook.
    """
    # a new function built from its parts
    rebuilt = types.FunctionType(
        fixed_function.__code__,  # the fixed copy's compiled body
        module_names,  # where it looks up names: the original's module
        fixed_function.__name__,  # its name, e.g. '_fetch'
        fixed_function.__defaults__,  # default values of its parameters
        fixed_function.__closure__,  # variables it captured; usually none
    )
    # default values of its keyword-only parameters
    rebuilt.__kwdefaults__ = fixed_function.__kwdefaults__
    rebuilt.__doc__ = fixed_function.__doc__  # its docstring
    return rebuilt


def _replace_references(original: Callable, rebuilt: Callable) -> list[str]:
    """Point every library name holding the original at the fixed copy.

    Args:
        original: The operator function as the library defines it.
        rebuilt: The fixed copy, rebuilt in the original's module.

    Returns:
        The modules where a name was replaced: the one defining the
        original and every one importing it, e.g.
        ['solantis_operators.web_lookup.fetch',
         'solantis_operators.web_lookup.extract'].
    """
    # the original itself, or a fixed copy of it already in use this run;
    # .get returns None when there is none yet
    replaced_versions = [original, _fixes_in_use.get(original)]
    replaced_in = []
    # every loaded module of the library; sys.modules holds all modules
    # loaded in the notebook, by name; list() takes a copy to loop over
    library_modules = [
        module
        for module_name, module in list(sys.modules.items())
        if module_name.startswith('solantis_operators')
    ]
    for module in library_modules:
        # vars(module) is the module's names, e.g. {'fetch': fetch, ...};
        # list() takes a copy, since the loop replaces names in it
        for name, value in list(vars(module).items()):
            if any(value is version for version in replaced_versions):
                # module.name = rebuilt, e.g. extract._fetch = rebuilt
                setattr(module, name, rebuilt)
                replaced_in.append(module.__name__)
    _fixes_in_use[original] = rebuilt
    return sorted(set(replaced_in))


def use_local_fix(fixed_function: Callable) -> None:
    """Use a fixed copy of an operator function for the rest of this
    notebook run.

    Define the fixed copy in a code cell with the exact name and inputs
    of the function it replaces, then call use_local_fix on it in the
    same cell. Example cell:

        def _extract_values_from_pages(
            llm, key_columns, key_values, pages, extract_instructions
        ):
            ...  # the function's code with your fix

        use_local_fix(_extract_values_from_pages)

    Args:
        fixed_function: The fixed copy, e.g. _extract_values_from_pages.

    Returns:
        None. Prints where the fixed copy is now used, e.g.
            use_local_fix replaced _extract_values_from_pages in
            solantis_operators.web_lookup.extract
    """
    name = fixed_function.__name__  # e.g. '_extract_values_from_pages'
    originals = find_operator_functions(name)
    if not originals:
        # up to three library names that look like the one given
        similar = difflib.get_close_matches(
            name, list_operator_function_names(), n=3
        )
        raise ValueError(
            f'No operator function is named {name!r}. Similar names are '
            f'{", ".join(similar) or "none"}. Give the fixed copy the exact '
            'name of the function it replaces.'
        )

    # the notebook's names, so its own calls, e.g. fetch(...), get the fix
    this_frame = inspect.currentframe()  # this function's running call
    assert this_frame is not None and this_frame.f_back is not None
    cell_frame = this_frame.f_back  # the call's caller: the notebook cell
    notebook_names = cell_frame.f_globals  # the cell's names: the notebook's

    for original in originals:
        # the loaded module that defines the original, e.g. extract.py
        module = sys.modules[original.__module__]
        rebuilt = _rebuild_in_module(fixed_function, vars(module))
        replaced_in = _replace_references(original, rebuilt)
        notebook_names[name] = rebuilt
        print(f'use_local_fix replaced {name} in {", ".join(replaced_in)}')
