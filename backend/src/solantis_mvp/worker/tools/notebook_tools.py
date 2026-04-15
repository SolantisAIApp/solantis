"""LLM-facing tools for the templating engineer to read and edit a notebook."""

import ast
import json
import logging
from typing import Annotated, Any, List

import nbformat
from langchain_core.tools import InjectedToolArg, tool

log = logging.getLogger('horizon.graph')

_MAX_OUTPUT_CHARS = 8000
_TRUNCATION_SUFFIX = '\n...[truncated]'

_VALID_TAGS = ('input', 'context', 'validation', 'output')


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


@tool
def read_notebook_cell(
    tag: str,
    notebook_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Read all notebook cells with the given metadata tag.

    Use this to inspect the input data, context cells (dataset profile,
    null report, the validation markdown describing what to validate),
    and the validation cell itself. Read the context cells before
    writing the validation cell so your assertions are grounded in the
    actual data shape and values.

    Args:
        tag: cell metadata tag. One of: "input" (data load cell),
            "context" (dataset profile, null report, validation
            markdown, and all markdown descriptions), "validation"
            (the cell you'll write to), "output" (write cell — for
            reference only).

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
    notebook = nbformat.read(notebook_uri, as_version=4)
    cells = _find_cells_by_tag(notebook, tag)
    if not cells:
        return json.dumps(
            {
                'error': (
                    f'No cells found with tag {tag!r}. Available tags: '
                    + ', '.join(_VALID_TAGS)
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
