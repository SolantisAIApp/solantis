"""Notebook execution via Celery task routing.

Provides run_notebook() — the single entry point used by both the
coding engineer's validate tool and the executor node. Uploads the
notebook and data files to S3, dispatches the execute_notebook Celery
task on the 'notebook' queue, and returns the structured result.
"""

import logging

from celery.result import allow_join_result

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import (
    build_notebook_s3_key,
    upload_file_to_s3,
)
from solantis_mvp.worker.tasks.execute_notebook import execute_notebook

log = logging.getLogger('horizon.notebook_executor')

_settings = Settings()


def run_notebook(
    notebook_uri: str,
    data_uris: list[str],
    user_id: str,
    run_id: str,
    stop_before_tag: str | None = None,
    output_data_uri: str | None = None,
) -> dict:
    """Execute a notebook in an isolated Celery worker.

    Uploads notebook and data files to S3, dispatches the
    execute_notebook task on the 'notebook' queue, waits for the
    result, and returns it.

    Args:
        notebook_uri: Local filesystem path to the .ipynb file.
        data_uris: Local paths to data files the notebook depends
            on (e.g. input parquet). Uploaded to S3 so the notebook
            worker can download them.
        user_id: User identifier for S3 namespacing.
        run_id: Run identifier for S3 namespacing.
        stop_before_tag: Passed through to execute_notebook. The
            validate tool passes "output"; the executor passes None.
        output_data_uri: Local path to the output data file the
            notebook will write. If set, the notebook executor
            uploads this file to S3 on success so the graph worker
            can download it back.

    Returns:
        {"passed": True} on success.
        {"passed": False, "cell_index": int, "error": str} on failure.
    """
    bucket = _settings.aws_data_bucket

    # upload notebook to S3
    notebook_s3_key = build_notebook_s3_key(notebook_uri, user_id, run_id)
    upload_file_to_s3(notebook_uri, notebook_s3_key, bucket)

    # upload data files the notebook reads
    data_s3_keys: list[str] = []
    for data_uri in data_uris:
        data_s3_key = build_notebook_s3_key(data_uri, user_id, run_id)
        upload_file_to_s3(data_uri, data_s3_key, bucket)
        data_s3_keys.append(data_s3_key)

    # build S3 key for the output data file if provided, notebook executor
    # will upload the file to S3 on success
    output_data_s3_key = None
    if output_data_uri is not None:
        output_data_s3_key = build_notebook_s3_key(
            output_data_uri, user_id, run_id
        )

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
    with allow_join_result():
        result = execute_notebook.delay(
            notebook_s3_key,
            data_s3_keys,
            stop_before_tag,
            output_data_s3_key,
        ).get(timeout=300)

    log.info(
        '📥 [notebook_executor] result passed=%s',
        result.get('passed'),
    )
    # returns the result - not the notebook file
    return result
