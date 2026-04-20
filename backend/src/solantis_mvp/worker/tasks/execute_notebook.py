"""Celery task for isolated notebook execution.

Runs on a dedicated 'notebook' queue consumed by a separate Celery worker
with its own resource limits. Both the coding engineer's validate tool
and the executor node dispatch work here via the notebook_executor helper.
"""

import ast
import logging
import traceback
from pathlib import Path

import nbformat
from celery.exceptions import SoftTimeLimitExceeded
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import (
    download_s3_to_tmp,
    upload_file_to_s3,
)
from solantis_mvp.worker.celery_app import app as celery_app

log = logging.getLogger('horizon.notebook_executor')

_settings = Settings()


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
    queue='notebook',
    soft_time_limit=240,
    time_limit=300,
)
def execute_notebook(
    notebook_s3_key: str,
    data_s3_keys: list[str],
    stop_before_tag: str | None = None,
    output_data_s3_key: str | None = None,
) -> dict:
    """Execute a notebook in an isolated kernel.

    Downloads notebook and data files from S3, runs cells sequentially
    with a fresh kernel, uploads the executed notebook back to S3,
    and returns a structured result.

    Args:
        notebook_s3_key: S3 key for the notebook file.
        data_s3_keys: S3 keys for data files the notebook reads
            (e.g. input parquet). Downloaded to /tmp/ so local paths
            in the notebook resolve.
        stop_before_tag: If set, skip cells with this tag and all
            cells after. The validate tool passes "output" to skip
            the output cell; the executor passes None to run all.
        output_data_s3_key: If set, upload the output data file
            written by the notebook's output cell back to S3 on
            success. The filename is extracted from the S3 key to
            find the local file at /tmp/{filename}.

    Returns:
        {"passed": True} on success.
        {"passed": False, "cell_index": int, "error": str} on failure.
    """
    bucket = _settings.aws_data_bucket

    try:
        # download notebook and all data files it depends on
        notebook_path = download_s3_to_tmp(notebook_s3_key, bucket)
        for data_key in data_s3_keys:
            download_s3_to_tmp(data_key, bucket)

        nb = nbformat.read(notebook_path, as_version=4)

        # fast-fail on syntax errors before starting a kernel
        syntax_error = _syntax_check_cells(nb)
        if syntax_error is not None:
            return syntax_error

        # determine which cells to execute based on stop_before_tag
        stop_idx = _find_stop_index(nb, stop_before_tag)
        executable_indices = [
            i
            for i, cell in enumerate(nb.cells)
            if cell.cell_type == 'code' and (stop_idx is None or i < stop_idx)
        ]

        # execute in a fresh kernel — each task invocation gets clean state
        client = NotebookClient(
            nb,
            timeout=120,
            allow_errors=False,
            record_timing=False,
        )

        with client.setup_kernel():
            # run cells top to bottom
            for cell_index in executable_indices:
                try:
                    client.execute_cell(
                        cell=nb.cells[cell_index],
                        cell_index=cell_index,
                    )
                except CellExecutionError as exc:
                    # save partial outputs for debugging, upload back
                    nbformat.write(nb, notebook_path)
                    upload_file_to_s3(notebook_path, notebook_s3_key, bucket)
                    return {
                        'passed': False,
                        'cell_index': cell_index,
                        'error': str(exc),
                    }

        # all cells passed — save outputs and upload executed notebook
        nbformat.write(nb, notebook_path)
        upload_file_to_s3(notebook_path, notebook_s3_key, bucket)

        # upload the output data file if requested — the executor
        # passes output_data_s3_key so the graph worker can
        # download the result parquet back from S3
        if output_data_s3_key is not None:
            output_filename = Path(output_data_s3_key).name
            output_local_path = f'/tmp/{output_filename}'
            if Path(output_local_path).exists():
                upload_file_to_s3(
                    output_local_path,
                    output_data_s3_key,
                    bucket,
                )

        return {'passed': True}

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
