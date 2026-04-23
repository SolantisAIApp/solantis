"""LLM-facing tools for notebook reading and editing.

Used by both the templating engineer (read_notebook_cell,
modify_notebook_cell) and the coding engineer (all other tools).
"""

import ast
import json
import logging
from typing import Annotated, Any, List, Literal

import jupytext  # type: ignore[import-untyped]
import nbformat
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.helpers.notebook_executor import run_notebook

log = logging.getLogger('horizon.graph')

_MAX_OUTPUT_CHARS = 8000
_TRUNCATION_SUFFIX = '\n...[truncated]'

_VALID_TAGS_TEMPLATING = ('input', 'context', 'validation', 'output')
_VALID_TAGS_CODING = _VALID_TAGS_TEMPLATING + ('task', 'code')
_IMMUTABLE_TAGS = ('input', 'context', 'task', 'validation', 'output')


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
        A list of notebook cells with the given tag.
    """
    return [
        cell
        for cell in notebook.cells
        if tag in (cell.metadata.get('tags') or [])
    ]


def _read_notebook_cell_impl(
    tag: str,
    notebook_uri: str,
    valid_tags: tuple[str, ...],
) -> str:
    """Shared implementation for read_notebook_cell variants."""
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
# Templating engineer tools
# ---------------------------------------------------------------------------


@tool
def read_notebook_cell(
    tag: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Read all notebook cells with the given metadata tag.

    Use this to inspect the input data, context cells (dataset profile,
    null report, the validation markdown describing what to validate,
    and source dataset and metadata if present), and the validation
    cell itself. Read the context cells before writing the validation
    cell so your assertions are grounded in the actual data shape and
    values.

    Args:
        tag: cell metadata tag. One of: "input" (data load cell),
            "context" (dataset profile, null report, validation
            markdown, all markdown descriptions, and source dataset
            and metadata if present), "validation" (the cell you'll
            write to), "output" (write cell — for reference only).

    Returns:
        JSON string with one of two shapes:

        Success — ``{"cells": [<cell>, ...]}`` where each cell has:
            - ``tag`` (str): the requested tag
            - ``cell_type`` (str): "code" or "markdown"
            - ``source`` (str): cell source code or markdown text
            - ``outputs`` (list[dict]): each with ``output_type``
              (str) and ``text`` (str); empty list for unexecuted
              cells

        Example:
            {"cells": [
                {"tag": "input", "cell_type": "code",
                 "source": "import polars as pl\\n...",
                 "outputs": [
                    {"output_type": "execute_result",
                     "text": "shape: (500, 12)\\n..."}
                 ]}
            ]}

        No match — ``{"error": "<message>"}``
    """
    return _read_notebook_cell_impl(tag, notebook_uri, _VALID_TAGS_TEMPLATING)


@tool
def modify_notebook_cell(
    source: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Write Python code into the validation cell of the notebook. Use
    assertion-based checks that raise on failure.

    Args:
        source: Python code to write into the validation cell.
            Overwrites any existing code in the cell.

    Returns:
        JSON string with one of two shapes:

        Success — ``{"status": str, "tag": str, "source_preview": str}``
            - ``status``: "success"
            - ``tag``: "validation"
            - ``source_preview``: first 200 chars of the written source

        Example:
            {"status": "success", "tag": "validation",
             "source_preview": "assert df['fuel_type'].null_count()..."}

        Validation failure — ``{"error": "<message>"}``
            Use the error message to correct and retry. Possible
            errors: empty source, invalid Python syntax, or missing
            ``assert`` statement.
    """
    if not source.strip():
        return json.dumps(
            {
                'error': (
                    'Source cannot be empty. Provide the validation code to '
                    'write into the cell.'
                )
            }
        )
    try:
        ast.parse(source)
    except SyntaxError as exc:
        return json.dumps(
            {
                'error': (
                    f'Source is not valid Python: {exc}. Fix the syntax and '
                    'try again.'
                )
            }
        )
    if 'assert' not in source:
        return json.dumps(
            {
                'error': (
                    'Validation cell must contain at least one assert '
                    'statement. Rewrite with assertion-based checks.'
                )
            }
        )

    notebook = nbformat.read(notebook_uri, as_version=4)
    validation_cells = _find_cells_by_tag(notebook, 'validation')
    if not validation_cells:
        return json.dumps(
            {
                'error': (
                    'Validation cell not found in notebook — the notebook '
                    'appears to be corrupted. Report this in your final '
                    'message and stop.'
                )
            }
        )
    # overwrite validation cell with the new source code
    validation_cells[0].source = source
    # write the notebook to the file system path
    nbformat.write(notebook, notebook_uri)

    # log the successful write
    log.info(
        '✍️  [notebook_tools] wrote validation cell (%d chars) in %r',
        len(source),  # length of the source code in validation cell
        notebook_uri,
    )

    # return success message to the LLM with code written, so the LLM can
    # inspect and decide whether to terminate the run or fix the code and retry
    # based on the source preview
    return json.dumps(
        {
            'status': 'success',
            'tag': 'validation',
            'source_preview': source[:200],
        }
    )


# ---------------------------------------------------------------------------
# Coding engineer tools
# ---------------------------------------------------------------------------


def _find_validation_code_index(nb: nbformat.NotebookNode) -> int:
    """Find the index of the first code cell tagged "validation"."""
    for i, cell in enumerate(nb.cells):
        if cell.cell_type == 'code' and 'validation' in (
            cell.metadata.get('tags') or []
        ):
            return i
    raise ValueError('No validation code cell found in notebook')


def _find_insertion_index(nb: nbformat.NotebookNode) -> int:
    """Find where to insert new cells in the working space.

    This is the index of the validation markdown cell — the markdown
    cell immediately before the validation code cell. New cells are
    inserted before it, pushing it and everything after it down.
    """
    val_idx = _find_validation_code_index(nb)
    if val_idx > 0 and nb.cells[val_idx - 1].cell_type == 'markdown':
        return val_idx - 1
    return val_idx


@tool
def read_notebook_cell_coding(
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
        tag: cell metadata tag. One of: "input" (data load cell),
            "context" (dataset profile, null report, all markdown
            descriptions, and source dataset and metadata if
            present), "task" (task instruction cell), "code"
            (cells you created), "validation" (assertion-based
            checks), "output" (write cell — for reference only).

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
    return _read_notebook_cell_impl(tag, notebook_uri, _VALID_TAGS_CODING)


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
    script = jupytext.writes(nb, fmt='py:percent')
    return script


@tool
def write_script(
    script: str,
    notebook_uri: Annotated[str, InjectedToolArg],
    step_id: Annotated[str, InjectedToolArg],
) -> str:
    """Draft the complete imputation solution as a single Python script.

    Use this to reason about the full transformation from input to
    output before structuring it into notebook cells. The draft is
    returned with line numbers for review. This does NOT modify the
    notebook.

    Args:
        script: Your complete Python script for the imputation step.

    Returns:
        The script with line numbers, plus the working space
        boundaries where your cells should go.
    """
    if not script.strip():
        return json.dumps({'error': 'Script cannot be empty.'})

    # save script to a temp file for debugging
    draft_path = f'/tmp/{step_id}_draft.py'
    with open(draft_path, 'w') as f:
        f.write(script)

    # add line numbers for review
    numbered_lines = [
        f'{i + 1:4d}  {line}' for i, line in enumerate(script.splitlines())
    ]
    numbered_script = '\n'.join(numbered_lines)

    # find the insertion boundaries for the instruction
    nb = nbformat.read(notebook_uri, as_version=4)

    task_idx = None
    for i, cell in enumerate(nb.cells):
        if 'task' in (cell.metadata.get('tags') or []):
            task_idx = i
    val_idx = _find_insertion_index(nb)

    log.info(
        '📝 [notebook_tools] saved draft script (%d lines) to %r',
        len(script.splitlines()),
        draft_path,
    )

    return (
        f'{numbered_script}\n\n'
        f'Draft saved. Next: structure into cells using '
        f'`write_markdown_cell` and `write_code_cell` in your working '
        f'space between the task cell at index {task_idx} and the '
        f'validation cell at index {val_idx}.'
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
    graph_mode: Annotated[Literal['sample', 'full'], InjectedToolArg],
) -> str:
    """Execute the notebook and check if the validation cell passes.

    Use this to confirm a complete solution, not to probe — you have
    a budget of 3 calls.

    On pass: the task is complete. Respond with your summary and stop.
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
        graph_mode=graph_mode,
        stop_before_tag='output',
        parameters=parameters,
    )
    return json.dumps(result)
