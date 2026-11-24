"""Writes what the step execution is doing to Redis as run events."""

import logging
from typing import Any

import polars as pl

from solantis_mvp.redis.run_events import add_run_event
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.state import PipelineBuilderState
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    merge_step_statuses,
)

log = logging.getLogger('solantis.graph')

NODE_NAME = 'step_dispatcher'
# the rows the dataset preview on the execution progress page shows
MAX_PREVIEW_ROWS = 8


def add_step_statuses_event(
    state: PipelineBuilderState,
    status_updates: list[StepStatus],
) -> None:
    """Add every step of the plan with its status to the run's events.

    Args:
        state: Current PipelineBuilderState with plan and user_plan.
        status_updates: The status changes this dispatcher run is about to
            save to state, e.g. the steps it starts.

    Returns:
        None.
    """
    if state.plan is None or state.user_plan is None:
        return
    status_by_step_id = {
        status.step_id: status
        for status in merge_step_statuses(state.step_statuses, status_updates)
    }
    # the user plan has no step ids, its steps are numbered by their
    # position in the plan
    user_step_by_number = {
        user_step.step_number: user_step
        for user_step in state.user_plan.fill_steps
    }
    steps = []
    for step_number, step in enumerate(state.plan.steps, start=1):
        step_status = status_by_step_id.get(step.step_id)
        user_step = user_step_by_number.get(step_number)
        cells_to_fill = (
            sum(column.filled for column in user_step.columns_filled)
            if user_step
            else 0
        )
        steps.append(
            {
                'step_number': step_number,
                'title': user_step.step_title if user_step else '',
                'status': step_status.status if step_status else 'pending',
                'target_columns': step.target_columns,
                'cells_to_fill': cells_to_fill,
                'cells_filled': (
                    step_status.cells_filled if step_status else None
                ),
            }
        )
    # the event's data, e.g. {'steps': [{'step_number': 1, 'title': 'Copy
    # `unit_price` from other rows', 'status': 'completed', 'target_columns':
    # ['unit_price'], 'cells_to_fill': 430, 'cells_filled': 402}]}
    add_run_event(state.run_id, 'step_statuses', NODE_NAME, {'steps': steps})


def choose_preview_rows(report: MissingValueReport, max_rows: int) -> list[int]:
    """Choose which rows of the user's dataset the execution progress page
    shows in the preview dataset.

    Args:
        report: The run's missing value report, whose columns hold their
            missing cells as spans of solantis_idx, e.g. (0, 2) for rows 0,
            1 and 2.
        max_rows: The most rows to choose, e.g. 8.

    Returns:
        The chosen rows' solantis_idx in file order, e.g. [1, 2]; between
        rows with as many missing cells, the earlier row is chosen.
    """
    spans = [span for column in report.columns for span in column.spans]
    if not spans:
        return []
    # one row per span with its first and last solantis_idx, e.g. the
    # spans (0, 2) and (5, 5) of `price` and (1, 1) of `city`
    spans_lf = pl.LazyFrame(
        {
            'start': [start for start, _ in spans],
            'end': [end for _, end in spans],
        },
        schema={'start': pl.Int64, 'end': pl.Int64},
    )
    # one solantis_idx per missing cell: a row with 3 missing cells has its
    # solantis_idx added 3 times
    missing_cells_lf = spans_lf.select(
        pl.int_ranges('start', pl.col('end') + 1).alias('solantis_idx')
    ).explode('solantis_idx', empty_as_null=False)
    # the preview shows the rows with the most missing cells across columns,
    # so the user sees the most cells fill in
    chosen_rows_lf = (
        missing_cells_lf.group_by('solantis_idx')
        .len(name='missing_cells')
        .sort(['missing_cells', 'solantis_idx'], descending=[True, False])
        .head(max_rows)
    )
    chosen_rows_df = chosen_rows_lf.collect(engine='streaming')
    return sorted(chosen_rows_df['solantis_idx'].to_list())


def choose_preview_columns(
    report: MissingValueReport, merged_dataset_uri: str
) -> list[str]:
    """Choose which columns the preview dataset shows: those with missing
    cells, in the order of the user's file.

    Args:
        report: The run's missing value report, listing the columns with
            missing cells.
        merged_dataset_uri: The merged dataset's URI, whose column order is
            the user's file order.

    Returns:
        The column names, e.g. ['unit_price', 'quantity'].
    """
    columns_with_missing = {column.name for column in report.columns}
    file_columns = pl.scan_parquet(merged_dataset_uri).collect_schema().names()
    return [column for column in file_columns if column in columns_with_missing]


def read_preview_rows(
    merged_dataset_uri: str,
    preview_solantis_idxs: list[int],
    columns: list[str],
) -> dict[str, Any]:
    """Read the dataset preview's rows from the run's merged dataset.

    The merged dataset holds the user's data with the values of every step
    merged so far, so each read shows the preview rows as filled by then.

    Args:
        merged_dataset_uri: The merged dataset's URI, e.g. an s3:// URI.
        preview_solantis_idxs: The solantis_idx of the rows the preview
            shows, from choose_preview_rows.
        columns: The columns the preview shows, e.g. ['price', 'city'].

    Returns:
        The dataset_preview event's data, e.g. {'columns': ['price'],
        'rows': [{'row_number': 1, 'values': ['34.9']}]}, with a missing
        cell as None.
    """
    # each preview column as text, with a blank cell as None, since the
    # missing value report counts a blank cell as missing
    text_columns = []
    for column in columns:
        as_text = pl.col(column).cast(pl.String)
        is_blank = as_text.str.strip_chars() == ''
        text_columns.append(
            pl.when(is_blank).then(None).otherwise(as_text).alias(column)
        )
    preview_lf = (
        pl.scan_parquet(merged_dataset_uri)
        .filter(pl.col('solantis_idx').is_in(preview_solantis_idxs))
        .select('solantis_idx', *text_columns)
        .sort('solantis_idx')
    )
    preview_df = preview_lf.collect()
    return {
        'columns': columns,
        'rows': [
            {
                # solantis_idx counts rows from 0 and people from 1, so
                # solantis_idx 0 shows as row 1, the file's first data row
                'row_number': row['solantis_idx'] + 1,
                'values': [row[column] for column in columns],
            }
            for row in preview_df.iter_rows(named=True)
        ],
    }


def add_dataset_preview_event(
    run_id: str,
    merged_dataset_uri: str,
    preview_solantis_idxs: list[int],
    columns: list[str],
) -> None:
    """Add the dataset preview, as filled so far, to the run's events.

    A failure to read the merged dataset is only logged, since a missing
    preview must never stop a run.

    Args:
        run_id: The run's id.
        merged_dataset_uri: The merged dataset's URI, e.g. an s3:// URI.
        preview_solantis_idxs: The solantis_idx of the rows the preview
            shows, from choose_preview_rows.
        columns: The columns the preview shows, e.g. ['price', 'city'].

    Returns:
        None.
    """
    try:
        preview = read_preview_rows(
            merged_dataset_uri, preview_solantis_idxs, columns
        )
    except Exception as error:
        log.warning(
            '⚠️ [step_dispatcher] dataset preview not read run_id=%s error=%s',
            run_id,
            error,
        )
        return
    add_run_event(run_id, 'dataset_preview', NODE_NAME, preview)
