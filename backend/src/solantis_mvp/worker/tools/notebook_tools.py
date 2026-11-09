"""LLM-facing tools the engineer uses to read and edit step notebooks."""

import ast
import json
import logging
from pathlib import Path
from typing import Annotated, Any, List

import jupytext  # type: ignore[import-untyped]
import nbformat
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.helpers.cost_and_runtime import (
    record_notebook_costs,
)
from solantis_mvp.worker.helpers.notebook_builder import INPUT_COPY_NAME
from solantis_mvp.worker.helpers.notebook_executor import run_notebook

log = logging.getLogger('solantis.graph')

_MAX_OUTPUT_CHARS = 8000
_TRUNCATION_SUFFIX = '\n...[truncated]'

# tags read_notebook_cell accepts: the cells the engineer can read,
# including locked ones
_READABLE_TAGS = (
    'input',
    'context',
    'validation',
    'output',
    'task',
    'code',
    'operator_parameters',
    'operator_call',
)
# cells the engineer's edit tools refuse to change; operator_call cells are
# the locked calls of an operator notebook
_IMMUTABLE_TAGS = (
    'input',
    'context',
    'task',
    'validation',
    'output',
    'operator_call',
)


def _render_output(output: Any) -> dict:
    """Extract LLM-readable text from a single nbformat cell output.

    Args:
        output: One entry from a notebook cell's nbformat ``outputs`` list.
        ``{"output_type": str, "text": str}`` — text is truncated
          and empty when no text is found.
    """
    output_type = output.get('output_type', 'display_data')
    data = output.get('data', {}) or {}
    text: str = ''

    # Preference 1: plain-text repr (cleanest for LLM consumption)
    if 'text/plain' in data:
        raw = data['text/plain']
        text = raw if isinstance(raw, str) else ''.join(raw)

    # Preference 2: HTML with tags stripped (rich DataFrame reprs, etc.)
    elif 'text/html' in data:
        raw = data['text/html']
        html = raw if isinstance(raw, str) else ''.join(raw)
        # Minimal character-walk tag stripper — drops everything inside <...>
        text = ''
        in_tag = False
        for char in html:
            if char == '<':
                in_tag = True
            elif char == '>':
                in_tag = False
            elif not in_tag:
                text += char

    # Preference 3: top-level 'text' field (stdout/stderr stream outputs)
    elif 'text' in output:
        raw = output['text']
        text = raw if isinstance(raw, str) else ''.join(raw)

    if len(text) > _MAX_OUTPUT_CHARS:
        text = text[:_MAX_OUTPUT_CHARS] + _TRUNCATION_SUFFIX

    # return the output format type and the extracted text
    return {'output_type': output_type, 'text': text}


def _is_hidden_cell(cell: nbformat.NotebookNode) -> bool:
    """Check whether a cell is hidden from the engineer.

    Args:
        cell: A notebook cell.

    Returns:
        True for a cell with Jupyter's collapsed flag, such as the hidden
        copy of df_input, e.g. metadata {"jupyter": {"source_hidden":
        true}}; False for every other cell.
    """
    return bool(cell.metadata.get('jupyter', {}).get('source_hidden'))


def _find_cells_by_tag(
    notebook: nbformat.NotebookNode,
    tag: str,
) -> List[nbformat.NotebookNode]:
    """
    Find notebook cells by metadata tag.

    Args:
        notebook: The notebook object to search.
        tag: The tag to search for. Available tags: input, context, validation,
        output.

    Returns:
        A list of notebook cells with the given tag, without hidden cells.
    """
    return [
        cell
        for cell in notebook.cells
        if tag in (cell.metadata.get('tags') or [])
        and not _is_hidden_cell(cell)
    ]


def _read_notebook_cell_impl(
    tag: str,
    notebook_uri: str,
    valid_tags: tuple[str, ...],
) -> str:
    """Read the cells with the given tag, with their outputs, as JSON."""
    notebook = nbformat.read(notebook_uri, as_version=4)
    cells = _find_cells_by_tag(notebook, tag)
    if not cells:
        return json.dumps(
            {
                'error': (
                    f'No cells found with tag {tag!r}. Available tags: '
                    + ', '.join(valid_tags)
                    + '.'
                )
            }
        )

    rendered = [
        {
            'tag': tag,
            'cell_type': cell.cell_type,
            'source': cell.source,
            'outputs': [
                _render_output(out) for out in (cell.get('outputs') or [])
            ],
        }
        for cell in cells
    ]
    return json.dumps({'cells': rendered})


# ---------------------------------------------------------------------------
# Engineer tools
# ---------------------------------------------------------------------------


def _find_validation_code_index(nb: nbformat.NotebookNode) -> int:
    """Find the index of the first code cell tagged "validation"."""
    for index, cell in enumerate(nb.cells):
        if cell.cell_type == 'code' and 'validation' in (
            cell.metadata.get('tags') or []
        ):
            return index
    raise ValueError('No validation code cell found in notebook')


def _find_insertion_index(nb: nbformat.NotebookNode) -> int:
    """Find where to insert new cells in the working space.

    New cells are inserted before the returned index, pushing the cell
    there and everything after it down.

    Args:
        nb: The step notebook.

    Returns:
        In an operator notebook, the index of the first operator call
        cell, so a local fix is defined above the calls that use it;
        otherwise the index of the validation code cell.
    """
    for index, cell in enumerate(nb.cells):
        if 'operator_call' in (cell.metadata.get('tags') or []):
            return index
    return _find_validation_code_index(nb)


@tool
def read_notebook_cell(
    tag: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Read all notebook cells with the given metadata tag, including
    their execution outputs.

    Use this to see the actual data — dataframe shapes, metadata,
    profile values, source dataset contents — that ``read_notebook``
    does not show. Read the context and input cells to ground your
    code in the real data before writing.

    Args:
        tag: cell metadata tag. One of: "input" (imports and data load
            cells), "context" (dataset profile, missing value summary,
            all markdown descriptions, and source dataset and metadata if
            present), "task" (task instruction cell), "code" (cells
            you created), "validation" (assertion-based checks),
            "output" (write cell — for reference only), and in an
            operator notebook "operator_parameters" (the values the
            operator functions run with) and "operator_call" (the
            locked calls of the operator functions with their
            headings and outputs).

    Returns:
        JSON string with one of two shapes:

        Success — ``{"cells": [<cell>, ...]}`` where each cell has:
            - ``tag`` (str): the requested tag
            - ``cell_type`` (str): "code" or "markdown"
            - ``source`` (str): cell source code or markdown text
            - ``outputs`` (list[dict]): each with ``output_type``
              (str) and ``text`` (str); empty list for unexecuted
              cells

        No match — ``{"error": "<message>"}``
    """
    return _read_notebook_cell_impl(tag, notebook_uri, _READABLE_TAGS)


@tool
def read_notebook(
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Read the entire notebook as a Python script.

    Returns the full notebook as a script where each cell is separated
    by markers. Shows source code only, not execution outputs — use
    ``read_notebook_cell`` to see execution outputs like dataframe
    shapes and metadata.

    Returns:
        The notebook as a Python script string.
    """
    nb = nbformat.read(notebook_uri, as_version=4)
    # a hidden cell shows only as a comment, without its code and metadata,
    # so the cells keep their count; the file itself is not changed
    for cell in nb.cells:
        if _is_hidden_cell(cell):
            cell.source = '# hidden cell, cannot be edited'
            cell.metadata = {}
    script = jupytext.writes(nb, fmt='py:percent')
    return script


@tool
def write_script(
    script: str,
    notebook_uri: Annotated[str, InjectedToolArg],
    step_id: Annotated[str, InjectedToolArg],
) -> str:
    """Draft the complete recovery solution as a single Python script.

    Use this to reason about the full transformation from input to
    output before structuring it into notebook cells. The draft is
    returned with line numbers for review. This does NOT modify the
    notebook.

    Args:
        script: Your complete Python script for the recovery step.

    Returns:
        The script with line numbers, plus the working space
        boundaries where your cells should go.
    """
    if not script.strip():
        return json.dumps({'error': 'Script cannot be empty.'})

    # save script to a temp file for debugging, next to the step notebook
    # in the run folder, e.g. steps/step_1_draft.py
    draft_path = str(Path(notebook_uri).with_name(f'{step_id}_draft.py'))
    with open(draft_path, 'w') as f:
        f.write(script)

    # add line numbers for review
    numbered_lines = [
        f'{i + 1:4d}  {line}' for i, line in enumerate(script.splitlines())
    ]
    numbered_script = '\n'.join(numbered_lines)

    # find the working space boundaries for the instruction: new cells go
    # before the insertion index, which in an operator notebook is the first
    # operator call and otherwise the validation cell
    nb = nbformat.read(notebook_uri, as_version=4)
    insert_idx = _find_insertion_index(nb)
    is_operator_notebook = 'operator_call' in (
        nb.cells[insert_idx].metadata.get('tags') or []
    )
    # the working space starts after the Operator parameters cell in an
    # operator notebook and after the task cell otherwise
    start_tag = 'operator_parameters' if is_operator_notebook else 'task'
    start_idx = max(
        index
        for index, cell in enumerate(nb.cells)
        if start_tag in (cell.metadata.get('tags') or [])
    )
    if is_operator_notebook:
        boundaries = (
            f'between the Operator parameters cell at index {start_idx} and '
            f'the first operator call at index {insert_idx}. Cells you add '
            'there run before every operator call.'
        )
    else:
        boundaries = (
            f'between the task cell at index {start_idx} and the '
            f'validation cell at index {insert_idx}.'
        )

    log.info(
        '📝 [notebook_tools] saved draft script (%d lines) to %r',
        len(script.splitlines()),
        draft_path,
    )

    return (
        f'{numbered_script}\n\n'
        f'Draft saved. Next: structure into cells using '
        f'`write_markdown_cell` and `write_code_cell` in your working '
        f'space {boundaries}'
    )


@tool
def write_markdown_cell(
    markdown: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Insert a new markdown cell into your working space.

    The cell is placed at the end of the working space, before the
    validation section. All cells you create are tagged "code"
    regardless of cell type — this marks them as your work and
    distinguishes them from immutable cells.

    Args:
        markdown: Your markdown content for the cell.

    Returns:
        JSON string — ``{"index": <int>, "tag": "code"}`` on success,
        ``{"error": "<message>"}`` on failure.
    """
    if not markdown.strip():
        return json.dumps({'error': 'Markdown content cannot be empty.'})

    nb = nbformat.read(notebook_uri, as_version=4)

    # check if the seed cell (last "code"-tagged cell) is still
    # the placeholder — if so, replace it instead of inserting
    _SEED_PLACEHOLDER = '# your code goes here'
    code_cells = [
        (i, cell)
        for i, cell in enumerate(nb.cells)
        if 'code' in (cell.metadata.get('tags') or [])
    ]
    if code_cells:
        last_idx, last_cell = code_cells[-1]
        src = last_cell.source.strip()
        if not src or src == _SEED_PLACEHOLDER:
            new_cell = nbformat.v4.new_markdown_cell(source=markdown)
            new_cell.metadata['tags'] = ['code']
            nb.cells[last_idx] = new_cell
            nbformat.write(nb, notebook_uri)
            return json.dumps({'index': last_idx, 'tag': 'code'})

    # otherwise insert a new markdown cell before the validation section
    insert_idx = _find_insertion_index(nb)
    new_cell = nbformat.v4.new_markdown_cell(source=markdown)
    new_cell.metadata['tags'] = ['code']
    nb.cells.insert(insert_idx, new_cell)
    nbformat.write(nb, notebook_uri)

    return json.dumps({'index': insert_idx, 'tag': 'code'})


@tool
def stop_step(
    reason: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Stop this step because it cannot be fixed.

    Args:
        reason: One plain sentence of at most about 25 words, without code
            or error names, saying what went wrong and why it cannot be
            fixed. For example "The uploaded supplier file does not list
            the product codes of the rows missing a price, so their prices
            cannot be looked up by product code."

    Returns:
        JSON string ``{"stopped": true}``; the step ends as not completed
        with this reason.
    """
    # write the reason into the notebook with write_markdown_cell's own code:
    # @tool made it a tool object, and .func is the plain function inside
    write_markdown_cell.func(  # type: ignore[attr-defined]
        markdown=f'This step cannot run: {reason}', notebook_uri=notebook_uri
    )
    return json.dumps({'stopped': True})


@tool
def write_code_cell(
    code: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Insert a new code cell into your working space.

    The cell is placed at the end of the working space, before the
    validation section. All cells you create are tagged "code"
    regardless of cell type — this marks them as your work and
    distinguishes them from immutable cells.

    Args:
        code: Your Python code for the cell.

    Returns:
        JSON string — ``{"index": <int>, "tag": "code"}`` on success,
        ``{"error": "<message>"}`` on failure.
    """
    if not code.strip():
        return json.dumps({'error': 'Code cannot be empty.'})

    try:
        # run a static syntax check and raise an error if the code is invalid
        # before even attempting to write the cell to the notebook
        ast.parse(code)
    except SyntaxError as exc:
        # return a descriptive error message if the code is invalid
        return json.dumps(
            {'error': f'Invalid Python syntax: {exc}. Fix and retry.'}
        )

    # the hidden copy of df_input, which df_input is restored from before
    # the validation cell, can never be used by the engineer's code
    if INPUT_COPY_NAME in code:
        return json.dumps(
            {
                'error': f'Your code uses {INPUT_COPY_NAME}, a variable of '
                'a hidden cell that code cannot use. Work on df.'
            }
        )

    nb = nbformat.read(notebook_uri, as_version=4)

    # check if the seed cell (last "code"-tagged cell) is still
    # the placeholder — if so, replace it instead of inserting
    _SEED_PLACEHOLDER = '# your code goes here'
    code_cells = [
        (i, cell)
        for i, cell in enumerate(nb.cells)
        if 'code' in (cell.metadata.get('tags') or [])
    ]
    if code_cells:
        last_idx, last_cell = code_cells[-1]
        src = last_cell.source.strip()
        if not src or src == _SEED_PLACEHOLDER:
            new_cell = nbformat.v4.new_code_cell(source=code)
            new_cell.metadata['tags'] = ['code']
            nb.cells[last_idx] = new_cell
            nbformat.write(nb, notebook_uri)
            return json.dumps({'index': last_idx, 'tag': 'code'})

    # otherwise insert before the validation section
    insert_idx = _find_insertion_index(nb)
    new_cell = nbformat.v4.new_code_cell(source=code)
    new_cell.metadata['tags'] = ['code']
    nb.cells.insert(insert_idx, new_cell)
    nbformat.write(nb, notebook_uri)

    return json.dumps({'index': insert_idx, 'tag': 'code'})


@tool
def edit_code_cell(
    index: int,
    code: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Replace the content of an existing code cell at the given index.

    Can only modify cells you created (tagged "code"). Immutable cells
    (input, context, task, validation, output) are rejected.

    Args:
        index: The cell index in the notebook.
        code: The new Python code for the cell.

    Returns:
        JSON string — ``{"index": <int>, "tag": "code",
        "source_preview": <str>}`` on success,
        ``{"error": "<message>"}`` on failure.
    """
    if not code.strip():
        return json.dumps({'error': 'Code cannot be empty.'})

    try:
        ast.parse(code)
    except SyntaxError as exc:
        return json.dumps(
            {'error': f'Invalid Python syntax: {exc}. Fix and retry.'}
        )

    # the hidden copy of df_input, which df_input is restored from before
    # the validation cell, can never be used by the engineer's code
    if INPUT_COPY_NAME in code:
        return json.dumps(
            {
                'error': f'Your code uses {INPUT_COPY_NAME}, a variable of '
                'a hidden cell that code cannot use. Work on df.'
            }
        )

    nb = nbformat.read(notebook_uri, as_version=4)

    if index < 0 or index >= len(nb.cells):
        return json.dumps(
            {'error': f'Index {index} out of range (0–{len(nb.cells) - 1}).'}
        )

    cell = nb.cells[index]
    tags = cell.metadata.get('tags') or []

    if cell.cell_type != 'code':
        return json.dumps(
            {
                'error': f'Cell at index {index} is a {cell.cell_type} cell, '
                'not a code cell. Use edit_markdown_cell for markdown.'
            }
        )

    # reject edits to immutable cells
    if set(tags) & set(_IMMUTABLE_TAGS):
        return json.dumps(
            {
                'error': f'Cell at index {index} is immutable '
                f'(tags: {tags}). You can only edit cells you created.'
            }
        )

    cell.source = code
    nbformat.write(nb, notebook_uri)

    return json.dumps(
        {
            'index': index,
            'tag': 'code',
            'source_preview': code[:200],
        }
    )


@tool
def edit_markdown_cell(
    index: int,
    markdown: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Replace the content of an existing markdown cell at the given
    index.

    Use this to update a markdown heading after editing the code cell
    it describes, so the heading stays in sync with the code.

    Can only modify cells you created (tagged "code"). Immutable cells
    (input, context, task, validation, output) are rejected.

    Args:
        index: The cell index in the notebook.
        markdown: The new markdown content for the cell.

    Returns:
        JSON string — ``{"index": <int>, "tag": "code",
        "source_preview": <str>}`` on success,
        ``{"error": "<message>"}`` on failure.
    """
    if not markdown.strip():
        return json.dumps({'error': 'Markdown content cannot be empty.'})

    nb = nbformat.read(notebook_uri, as_version=4)

    if index < 0 or index >= len(nb.cells):
        return json.dumps(
            {'error': f'Index {index} out of range (0–{len(nb.cells) - 1}).'}
        )

    cell = nb.cells[index]
    tags = cell.metadata.get('tags') or []

    if cell.cell_type != 'markdown':
        return json.dumps(
            {
                'error': f'Cell at index {index} is a {cell.cell_type} cell, '
                'not a markdown cell. Use edit_code_cell for code.'
            }
        )

    if set(tags) & set(_IMMUTABLE_TAGS):
        return json.dumps(
            {
                'error': f'Cell at index {index} is immutable '
                f'(tags: {tags}). You can only edit cells you created.'
            }
        )

    cell.source = markdown
    nbformat.write(nb, notebook_uri)

    return json.dumps(
        {
            'index': index,
            'tag': 'code',
            'source_preview': markdown[:200],
        }
    )


@tool
def validate(
    notebook_uri: Annotated[str, InjectedToolArg],
    parameters: Annotated[dict, InjectedToolArg],
    user_id: Annotated[str, InjectedToolArg],
    run_id: Annotated[str, InjectedToolArg],
) -> str:
    """Execute the notebook and check if the validation cell passes.

    Use this to confirm a complete solution, not to probe — you have
    a budget of 2 calls.

    On pass: the task is complete.
    On fail: read the error, identify the failing cell, and fix it
    using ``edit_code_cell`` and ``edit_markdown_cell``. If the fix
    affects other cells, update those too.

    Returns:
        JSON string with one of two shapes:

        Pass — ``{"passed": true}``

        Fail — ``{"passed": false, "cell_index": <int>,
        "error": "<traceback>"}``
    """
    result = run_notebook(
        notebook_uri=notebook_uri,
        user_id=user_id,
        run_id=run_id,
        parameters=parameters,
    )
    # the notebook's LLM calls and web requests go to the run's cost table
    # and are taken out of the result, so the engineer never reads them
    record_notebook_costs('engineer', result.pop('notebook_costs', None))
    return json.dumps(result)
