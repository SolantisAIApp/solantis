"""Notebook execution via Celery task routing.

Provides run_notebook() — the single entry point used by both the
engineer's validate tool and the operator_executor node. Uploads the
notebook to S3 and dispatches the execute_notebook Celery task on the
'sandbox' queue. Data files (input/output datasets, sources) are read
and written by the notebook directly from S3 via polars, so no data
upload/download is needed here.
"""

import logging
import shutil
from datetime import datetime
from pathlib import Path

from celery.exceptions import SoftTimeLimitExceeded
from celery.result import allow_join_result
from langsmith import trace, traceable
from langsmith.run_helpers import get_current_run_tree
from langsmith.run_trees import RunTree

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import (
    build_executed_notebook_key,
    build_notebook_s3_key,
    download_s3_to_tmp,
    generate_run_tmp_path,
    upload_file_to_s3,
)
from solantis_mvp.worker.helpers.cost_and_runtime import (
    add_web_search_cost_to_trace,
    count_tavily_credits,
)
from solantis_mvp.worker.schemas.plan import EnrichedStep
from solantis_mvp.worker.tasks.execute_notebook import execute_notebook

log = logging.getLogger('solantis.notebook_executor')

_settings = Settings()  # type: ignore[call-arg]


def _trace_cell_runs(
    notebook_run: RunTree,
    cell_run_metadata: list[dict],
    error: str | None,
) -> None:
    """Add each cell that ran as an entry under the notebook run's
    `run step notebook` entry in the trace.

    Args:
        notebook_run: The `run step notebook` entry.
        cell_run_metadata: Each cell's tag, times and status from the
            sandbox, e.g. [{"tag": "code", "start_time":
            "2026-11-21T14:00:01.2Z", "end_time": "2026-11-21T14:00:41.9Z",
            "status": "completed"}].
        error: The failed cell's error trace, or None when all passed.
    """
    for cell in cell_run_metadata:
        if cell['start_time'] is None:
            continue
        start_time = datetime.fromisoformat(cell['start_time'])
        # a cell with no end time shows as taking no time
        end_time = (
            datetime.fromisoformat(cell['end_time'])
            if cell['end_time']
            else start_time
        )
        # the cell's entry, named by its tag, with the validation cell's
        # printed counts as output and the error on the failed cell
        cell_entry = notebook_run.create_child(
            name=cell['tag'] or 'cell',
            start_time=start_time,
            end_time=end_time,
            outputs={'stdout': cell['stdout']} if 'stdout' in cell else None,
            error=error if cell['status'] == 'failed' else None,
        )
        # sends the entry to LangSmith
        cell_entry.post()


def open_step_trace_entry(step: EnrichedStep) -> trace:
    """Open a trace entry named after a step, for a step node to do its
    work under, so steps running in parallel can be told apart.

    Args:
        step: The step the node runs.

    Returns:
        LangSmith's trace object, to use in a with block; the step's row
        in the trace runs as long as the block does.
    """
    columns = ', '.join(step.target_columns)
    strategy = step.strategy.replace('_', ' ')
    # langsmith's trace creates a trace entry with this name, e.g.
    # 'step_3 · headquarters_city · web lookup'; LLM and tool calls made
    # inside the with block show under it
    return trace(name=f'{step.step_id} · {columns} · {strategy}')


def mark_trace_entry_failed(error: str) -> None:
    """Mark the trace entry of the code calling this as failed, so it
    shows red, e.g. the entry of a step that gave up.

    Args:
        error: Why it failed, e.g. 'Execution failed in cell 14: ...'.
    """
    # the trace entry of the code running now, e.g. the step's entry, or
    # None when tracing is off
    current_run = get_current_run_tree()
    if current_run is not None:
        current_run.error = error


# each call shows in the trace as `run step notebook`, with the notebook's
# file name as its input
@traceable(
    name='run step notebook',
    process_inputs=lambda args: {'notebook': Path(args['notebook_uri']).name},
)
def run_notebook(
    notebook_uri: str,
    user_id: str,
    run_id: str,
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
        parameters: If set, passed to Papermill to override defaults
            declared in the notebook's parameters-tagged cell.
            Typical keys: input_path, output_path, dataset_profile.

    Returns:
        {"passed": True} on success.
        {"passed": False, "cell_index": int, "error": str} on failure.
    """
    bucket = _settings.aws_data_bucket
    # get_current_run_tree() returns the run @traceable opened for this
    # call, or None when tracing is off
    notebook_run = get_current_run_tree()

    # upload notebook to S3
    notebook_s3_key = build_notebook_s3_key(notebook_uri, user_id, run_id)
    upload_file_to_s3(notebook_uri, notebook_s3_key, bucket)

    log.info(
        '📤 [run_notebook] sending notebook=%s to the sandbox worker',
        notebook_s3_key,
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
            notebook_s3_key=notebook_s3_key,
            parameters=parameters,
            # the sandbox keeps its copy of the notebook in this run's folder
            user_id=user_id,
            run_id=run_id,
            # RunTree.to_headers() gives this run's trace id and run id, so
            # another process can add runs under it
            trace_headers=notebook_run.to_headers() if notebook_run else None,
        ).get(timeout=300)

    # dict.pop takes the cell run metadata out of the result, so the
    # engineer's validate tool never returns it
    cell_run_metadata = result.pop('cell_runs', [])
    if notebook_run is not None:
        # RunTree.create_child per cell, under this run, sent with post()
        _trace_cell_runs(notebook_run, cell_run_metadata, result.get('error'))
        if not result.get('passed'):
            notebook_run.error = result.get('error')
    # the notebook's web searches, added after the cell entries exist,
    # because a new cell entry copies this entry's metadata and its cost
    add_web_search_cost_to_trace(
        count_tavily_credits(result.get('notebook_costs') or {})
    )

    log.info(
        '📥 [run_notebook] sandbox worker finished notebook=%s passed=%s',
        notebook_s3_key,
        result.get('passed'),
    )
    return result


def load_executed_notebook(
    notebook_uri: str,
    user_id: str,
    run_id: str,
) -> bool:
    """Replace a local step notebook with its last run's executed copy
    from S3.

    The executed copy holds every cell's output up to the end of the run
    or its error.

    Args:
        notebook_uri: Local filesystem path to the step notebook.
        user_id: User identifier for S3 namespacing.
        run_id: Run identifier for S3 namespacing.

    Returns:
        True when the local step notebook now holds the executed copy;
        False when the copy could not be downloaded and the local step
        notebook stays as it was.
    """
    notebook_s3_key = build_notebook_s3_key(notebook_uri, user_id, run_id)
    # the S3 key the step notebook's last run saved its executed copy to,
    # e.g. user_id/run_id/intermediary/step_1_notebook_executed.ipynb
    executed_s3_key = build_executed_notebook_key(notebook_s3_key)
    try:
        executed_path = download_s3_to_tmp(
            s3_key=executed_s3_key,
            bucket=_settings.aws_data_bucket,
            local_path=generate_run_tmp_path(
                user_id=user_id,
                run_id=run_id,
                folder='steps',
                # e.g. step_1_notebook_executed.ipynb
                file_name=Path(executed_s3_key).name,
            ),
        )
        # overwrite the local step notebook with the executed copy
        shutil.copyfile(executed_path, notebook_uri)
    # the graph task's time limit ends the run
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        log.warning(
            '🛠️  [engineer] could not load the executed notebook %s',
            executed_s3_key,
            exc_info=True,
        )
        return False
    return True
