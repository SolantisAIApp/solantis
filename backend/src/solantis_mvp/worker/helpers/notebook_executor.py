"""Notebook execution via Celery task routing.

Provides run_notebook() — the single entry point used by both the
coding engineer's validate tool and the executor node. Uploads the
notebook to S3 and dispatches the execute_notebook Celery task on the
'sandbox' queue. Data files (input/output datasets, sources) are read
and written by the notebook directly from S3 via polars, so no data
upload/download is needed here.
"""

import logging
from typing import Literal

from celery.result import allow_join_result

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import (
    build_notebook_s3_key,
    upload_file_to_s3,
)
from solantis_mvp.worker.tasks.execute_notebook import execute_notebook

log = logging.getLogger('horizon.notebook_executor')

_settings = Settings()  # type: ignore[call-arg]


def run_notebook(
    notebook_uri: str,
    user_id: str,
    run_id: str,
    graph_mode: Literal['sample', 'full'],
    stop_before_tag: str | None = None,
    parameters: dict | None = None,
) -> dict:
    """Execute a notebook in an isolated Celery worker.

    Uploads the notebook to S3, dispatches the execute_notebook task
    on the 'notebook' queue with optional parameter overrides, waits
    for the result, and returns it.

    Args:
        notebook_uri: Local filesystem path to the .ipynb file.
        user_id: User identifier for S3 namespacing.
        run_id: Run identifier for S3 namespacing.
        graph_mode: 'sample' or 'full' — partitions S3 artifacts by graph.
        stop_before_tag: Passed through to execute_notebook. The
            validate tool passes "output"; the executor passes None.
        parameters: If set, passed to Papermill to override defaults
            declared in the notebook's parameters-tagged cell.
            Typical keys: input_path, output_path, dataset_profile.

    Returns:
        {"passed": True} on success.
        {"passed": False, "cell_index": int, "error": str} on failure.
    """
    bucket = _settings.aws_data_bucket

    # upload notebook to S3
    notebook_s3_key = build_notebook_s3_key(
        notebook_uri, user_id, run_id, graph_mode
    )
    upload_file_to_s3(notebook_uri, notebook_s3_key, bucket)

    log.info(
        '📤 [notebook_executor] dispatching notebook=%s stop_before=%s',
        notebook_s3_key,
        stop_before_tag,
    )

    # dispatch to the 'notebook' Celery queue and block until the
    # notebook worker returns. The result is a dict with 'passed'
    # (bool), and on failure: 'cell_index' (int) + 'error' (str).
    # allow_join_result is safe here because the child task runs on
    # a separate worker (-Q notebook), so blocking cannot deadlock
    # the parent worker's concurrency pool.
    # TODO: dispatching via the imported task pulls papermill/nbformat
    # into the graph worker. Use celery_app.send_task('execute_notebook',
    # queue='sandbox') by name so the import can be dropped.
    with allow_join_result():
        result = execute_notebook.delay(
            notebook_s3_key,
            stop_before_tag,
            parameters,
        ).get(timeout=300)

    log.info(
        '📥 [notebook_executor] result passed=%s',
        result.get('passed'),
    )
    return result
