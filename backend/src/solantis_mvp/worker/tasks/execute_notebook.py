"""Celery task for isolated notebook execution.

Runs on the 'sandbox' queue, a shared isolated worker pool for heavy
or LLM-driven compute (this task plus run_sql_query). Both the coding
engineer's validate tool and the operator_executor node dispatch work here via
the notebook_executor helper.
"""

import ast
import json
import logging
import os
import re
import traceback
from pathlib import Path
from typing import Literal

import nbformat
import papermill as pm  # type: ignore[import-untyped]
from celery.exceptions import SoftTimeLimitExceeded
from papermill.exceptions import (  # type: ignore[import-untyped]
    PapermillExecutionError,
)

from solantis_mvp.config import Env, Settings
from solantis_mvp.helpers.file_storage import (
    build_executed_notebook_key,
    delete_run_tmp_file,
    download_s3_to_tmp,
    generate_run_tmp_path,
)
from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.helpers.cost_and_runtime import find_notebook_costs

log = logging.getLogger('solantis.notebook_executor')

_settings = Settings()  # type: ignore[call-arg]

# the most characters of an error trace returned to the agents; a longer
# trace keeps its end, which holds the failing lines and the error
MAX_ERROR_TRACE_CHARS = 8000
# terminal color codes in Papermill's trace: ESC, '[', digits and ';',
# then 'm', e.g. '\x1b[0;31mKeyError\x1b[0m' → 'KeyError' once removed
ANSI_COLOR_PATTERN = re.compile(r'\x1b\[[0-9;]*m')
# the trace entry of the step running this notebook, so the LLM calls made
# in the notebook show under that step, e.g.
# '{"langsmith-trace": "2026...Z9f1c..."}'
TRACE_PARENT_ENV_VAR = 'NOTEBOOK_TRACE_PARENT'


def _format_error_trace(error: PapermillExecutionError) -> str:
    """Turn a failed cell's error into a trace an agent can read.

    Args:
        error: Papermill's error for the failed cell.

    Returns:
        The error trace without color codes, ending with the error line,
        at most MAX_ERROR_TRACE_CHARS long. Example:
            Cell In[14], line 1
            ----> 1 fill_mask = build_fill_mask(df, found, ...)
            File .../solantis_operators/shared/fill_mask.py:58, in ...
            ColumnNotFoundError: isbn
    """
    trace = ANSI_COLOR_PATTERN.sub('', '\n'.join(error.traceback))
    # the error line itself, e.g. 'KeyError: isbn', in case the trace
    # lacks it
    error_line = f'{error.ename}: {error.evalue}'
    if error_line not in trace:
        trace = f'{trace}\n{error_line}'
    if len(trace) > MAX_ERROR_TRACE_CHARS:
        trace = '...[start of the trace cut]\n' + trace[-MAX_ERROR_TRACE_CHARS:]
    return trace


def _read_notebook_costs(nb: nbformat.NotebookNode) -> dict:
    """Read the LLM calls and web requests an executed notebook printed.

    Args:
        nb: The executed notebook, with its cells' outputs.

    Returns:
        The costs find_notebook_costs finds in the cells' printed output,
        e.g. {"llm_calls": [{"model": "claude-haiku-4-5-20251001",
        "input_tokens": 5187, "output_tokens": 810}], "requests":
        {"page": 1}}
    """
    printed = []
    for cell in nb.cells:
        for output in cell.get('outputs', []):
            if output.get('output_type') == 'stream':
                # a stream's text is a string, or a list of lines in an
                # older notebook format
                text = output.get('text', '')
                if isinstance(text, list):
                    text = ''.join(text)
                printed.append(text)
    return find_notebook_costs('\n'.join(printed))


def _read_cell_runs(nb: nbformat.NotebookNode) -> list[dict]:
    """Read how each code cell of an executed notebook ran, for its trace.

    Args:
        nb: The executed notebook, with Papermill's metadata on each cell.

    Returns:
        One cell run per code cell, in order. A cell that never ran is
        'pending' with no times. Example:
            [{"tag": "code", "start_time": "2026-11-21T14:00:01.2Z",
              "end_time": "2026-11-21T14:00:41.9Z", "status": "completed"},
             {"tag": "validation", ..., "status": "completed",
              "stdout": "ticker: 3 empty, 2 filled\\n"}]
    """
    cell_runs = []
    for cell in nb.cells:
        if cell.cell_type != 'code':
            continue
        papermill = cell.metadata.get('papermill', {})
        tags = cell.metadata.get('tags') or [None]
        cell_run = {
            'tag': tags[0],
            'start_time': papermill.get('start_time'),
            'end_time': papermill.get('end_time'),
            'status': papermill.get('status'),
        }
        if cell_run['tag'] == 'validation':
            # the validation cell's printed counts, e.g. 'ticker: 3 empty,
            # 2 filled'. A cell's outputs also hold errors and results, so
            # only the printed text, a 'stream' named 'stdout', is kept
            printed = []
            for output in cell.get('outputs', []):
                if (
                    output.get('output_type') == 'stream'
                    and output.get('name') == 'stdout'
                ):
                    # a string, or a list of lines in an older notebook format
                    text = output.get('text', '')
                    printed.append(''.join(text))
            cell_run['stdout'] = ''.join(printed)
        cell_runs.append(cell_run)
    return cell_runs


def _syntax_check_cells(nb: nbformat.NotebookNode) -> dict | None:
    """Run ast.parse on all code cells as a fast pre-execution check.

    Returns an error dict on the first syntax error found, or None if
    all cells parse cleanly.
    """
    for idx, cell in enumerate(nb.cells):
        if cell.cell_type != 'code' or not cell.source.strip():
            continue
        try:
            ast.parse(cell.source)
        except SyntaxError as exc:
            return {
                'passed': False,
                'cell_index': idx,
                'error': f'SyntaxError in cell {idx}: {exc}',
            }
    return None


# soft_time_limit=240: raises SoftTimeLimitExceeded after 4 min, allowing
# a structured error response before the hard kill.
# time_limit=300: hard kill after 5 min — last resort for hung kernels.
# Guards against infinite loops or expensive operations in LLM-generated
# code. Increase if steps legitimately need more compute time.
@celery_app.task(
    name='execute_notebook',
    queue='sandbox',
    soft_time_limit=240,
    time_limit=300,
)
def execute_notebook(
    notebook_s3_key: str,
    user_id: str,
    run_id: str,
    parameters: dict | None = None,
    trace_headers: dict | None = None,
) -> dict:
    """Execute a notebook via Papermill in an isolated kernel.

    Downloads the notebook from S3 for a syntax check, then runs every
    cell through Papermill, which injects the given parameters at the
    parameters-tagged cell. Data files are read and written by the
    notebook directly from S3 via polars.

    Args:
        notebook_s3_key: S3 key for the notebook file.
        user_id: The user the run belongs to, for the run's folder.
        run_id: The run's id, for the run's folder.
        parameters: If set, passed to Papermill to override defaults
            declared in the parameters-tagged cell. Typical keys:
            input_path, output_path, dataset_profile.
        trace_headers: The trace entry of the step running this notebook,
            when tracing is on.

    Returns:
        {"passed": True, "notebook_costs": dict, "cell_runs": list} on
        success. {"passed": False, "cell_index": int, "error": str} on
        failure, with "notebook_costs" and "cell_runs" when the notebook
        ran up to a failed cell.
    """
    bucket = _settings.aws_data_bucket
    # locally both workers share /tmp, so the sandbox keeps its notebook
    # copies apart from the graph worker's step notebooks
    folder: Literal['sandbox/steps', 'steps'] = (
        'sandbox/steps' if _settings.app_env == Env.local else 'steps'
    )

    # the sandbox's copy of the notebook, deleted again in the finally below
    notebook_path = generate_run_tmp_path(
        user_id=user_id,
        run_id=run_id,
        folder=folder,
        # e.g. step_1_notebook.ipynb
        file_name=Path(notebook_s3_key).name,
    )

    try:
        download_s3_to_tmp(
            s3_key=notebook_s3_key,
            bucket=bucket,
            local_path=notebook_path,
        )
        nb = nbformat.read(notebook_path, as_version=4)

        # Fast-fail on syntax errors before starting a kernel.
        syntax_error = _syntax_check_cells(nb)
        if syntax_error is not None:
            return syntax_error

        # Write the executed notebook to a separate S3 key so the
        # input notebook stays a clean, parameter-injectable
        # template for reuse in later runs. The engineer reads the
        # executed copy back to fix an operator step's failed run.
        # e.g. user_id/run_id/intermediary/step_1_notebook_executed.ipynb
        executed_s3_key = build_executed_notebook_key(notebook_s3_key)
        output_path = f's3://{bucket}/{executed_s3_key}'

        # makes the graph worker's trace entry for this step available to the
        # notebook's kernel, which starts with this worker's env vars
        if trace_headers is not None:
            os.environ[TRACE_PARENT_ENV_VAR] = json.dumps(trace_headers)

        executed_nb = pm.execute_notebook(
            notebook_path,
            output_path,
            parameters=parameters or {},
            kernel_name='python3',
            start_timeout=120,
        )

        # the LLM calls and web requests the notebook made, for the run's
        # cost table; the graph worker records them and never passes them on
        return {
            'passed': True,
            'notebook_costs': _read_notebook_costs(executed_nb),
            # each cell's tag, start and end time and status, plus the
            # validation cell's fill counts
            'cell_runs': _read_cell_runs(executed_nb),
        }

    except PapermillExecutionError as exc:
        failed_result = {
            'passed': False,
            'cell_index': exc.cell_index,
            'error': _format_error_trace(exc),
        }
        # the calls made before the error cost too; Papermill has written
        # the executed copy to S3, and without it the costs are left out
        try:
            executed_nb = pm.iorw.load_notebook_node(output_path)
            failed_result['notebook_costs'] = _read_notebook_costs(executed_nb)
            failed_result['cell_runs'] = _read_cell_runs(executed_nb)
        except Exception as read_error:
            log.warning(
                'could not read the costs of failed notebook %s: %s',
                output_path,
                read_error,
            )
        return failed_result

    except SoftTimeLimitExceeded:
        return {
            'passed': False,
            'cell_index': -1,
            'error': 'Notebook execution exceeded time limit (240s)',
        }
    except Exception:
        return {
            'passed': False,
            'cell_index': -1,
            'error': f'Unexpected error: {traceback.format_exc()}',
        }
    finally:
        # safe to delete: this copy is used only within this call. The
        # executed copy is in S3, where the engineer reads it back to fix a
        # failed step, and the next execution downloads the notebook anew
        delete_run_tmp_file(notebook_path)
        # the next notebook on this worker may belong to another step
        os.environ.pop(TRACE_PARENT_ENV_VAR, None)
