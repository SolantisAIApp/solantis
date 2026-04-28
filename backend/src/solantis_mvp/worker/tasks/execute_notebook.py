"""Celery task for isolated notebook execution.

Runs on the 'sandbox' queue, a shared isolated worker pool for heavy
or LLM-driven compute (this task plus run_sql_query). Both the coding
engineer's validate tool and the executor node dispatch work here via
the notebook_executor helper.
"""

import ast
import logging
import traceback
from pathlib import Path

import nbformat
import papermill as pm  # type: ignore[import-untyped]
from celery.exceptions import SoftTimeLimitExceeded
from papermill.exceptions import (  # type: ignore[import-untyped]
    PapermillExecutionError,
)

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import download_s3_to_tmp
from solantis_mvp.worker.celery_app import app as celery_app

log = logging.getLogger('horizon.notebook_executor')

_settings = Settings()  # type: ignore[call-arg]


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


def _find_stop_index(
    nb: nbformat.NotebookNode,
    stop_before_tag: str | None,
) -> int | None:
    """Find the first cell index with the given tag.

    Returns None if stop_before_tag is None or no cell has that tag,
    meaning all cells should be executed.
    """
    if stop_before_tag is None:
        return None
    for idx, cell in enumerate(nb.cells):
        tags = cell.metadata.get('tags') or []
        if stop_before_tag in tags:
            return idx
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
    stop_before_tag: str | None = None,
    parameters: dict | None = None,
) -> dict:
    """Execute a notebook via Papermill in an isolated kernel.

    Downloads the notebook from S3 for syntax check and (if needed)
    cell pre-filtering, then runs it through Papermill which injects
    the given parameters at the parameters-tagged cell. Data files
    are read and written by the notebook directly from S3 via polars.

    Args:
        notebook_s3_key: S3 key for the notebook file.
        stop_before_tag: If set, pre-filter cells so Papermill executes
            only cells before the first cell carrying this tag. The
            validate tool passes "output" to skip the output cell; the
            executor passes None to run all cells.
        parameters: If set, passed to Papermill to override defaults
            declared in the parameters-tagged cell. Typical keys:
            input_path, output_path, dataset_profile.

    Returns:
        {"passed": True} on success.
        {"passed": False, "cell_index": int, "error": str} on failure.
    """
    bucket = _settings.aws_data_bucket

    try:
        notebook_path = download_s3_to_tmp(notebook_s3_key, bucket)
        nb = nbformat.read(notebook_path, as_version=4)

        # Fast-fail on syntax errors before starting a kernel.
        syntax_error = _syntax_check_cells(nb)
        if syntax_error is not None:
            return syntax_error

        # Slice cells with nbformat and hand the filtered notebook
        # to Papermill.
        stop_idx = _find_stop_index(nb, stop_before_tag)
        if stop_idx is not None:
            nb.cells = nb.cells[:stop_idx]
            # Write the filtered notebook to a temp path so Papermill
            # has a file on disk to read.
            # e.g. /tmp/step_1_notebook-filtered.ipynb
            input_path = f'/tmp/{Path(notebook_s3_key).stem}-filtered.ipynb'
            nbformat.write(nb, input_path)
            # Validate path: throwaway output, only return dict matters.
            # e.g. /tmp/step_1_notebook-executed.ipynb
            output_path = f'/tmp/{Path(notebook_s3_key).stem}-executed.ipynb'
        else:
            input_path = notebook_path
            # Write the executed notebook to a separate S3 key so the
            # input notebook stays a clean, parameter-injectable
            # template for reuse in later runs. The executed copy is
            # kept for traceability only — not read back by the
            # pipeline or reused in future runs.
            # e.g. user_id/run_id/intermediary/step_1_notebook_executed.ipynb
            executed_s3_key = notebook_s3_key[: -len('.ipynb')] + (
                '_executed.ipynb'
            )
            output_path = f's3://{bucket}/{executed_s3_key}'

        pm.execute_notebook(
            input_path,
            output_path,
            parameters=parameters or {},
            kernel_name='python3',
            start_timeout=120,
        )

        return {'passed': True}

    except PapermillExecutionError as exc:
        return {
            'passed': False,
            'cell_index': exc.cell_index,
            'error': f'{exc.ename}: {exc.evalue}',
        }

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
