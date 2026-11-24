import logging
from typing import List, Literal, Optional, Tuple

import polars as pl

from solantis_mvp.worker.constants import (
    NULL_SCATTERED_AVG_SPAN_THRESHOLD,
)
from solantis_mvp.worker.schemas.null_reports import (
    ColMissingReport,
    ColMissingSummary,
    ColRLE,
    MissingValueReport,
    MissingValueReportSummary,
)

log = logging.getLogger('solantis.graph')

# ------------------------------------------------------------
# Methods used by the load_null_profiler node:
# ------------------------------------------------------------


# define helper functions
def _merge_spans(spans: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Merge overlapping per-column spans in a list of (start, end) tuples into
    dataset level spans.

    Input: List of spans tuples
    Output: List of spans tuples without overlaps
    """
    if not spans:
        return []

    # order spans ascending by start index - rearrange in place
    spans.sort(key=lambda x: x[0])

    # initialize new list starting at first index
    merged = [spans[0]]

    for start, end in spans[1:]:
        last_merged_start, last_merged_end = merged[-1]
        # if spans overlap start at union smallest value
        # and end at union largest value
        if start <= last_merged_end + 1:
            merged[-1] = (last_merged_start, max(last_merged_end, end))
        else:
            # otherewise if they don't overlap append the new span
            merged.append((start, end))

    return merged


def _build_rle_mask(mask: pl.Series) -> ColRLE:
    """Convert a boolean mask to a list of (start, end) spans (inclusive).

    Mask is a Polars boolean Series, return value describes null sequences in a
    column as (start_row, end_row) pairs where both indices are inclusive.
    """
    spans: ColRLE = []
    in_run = False
    start_idx = 0

    # idx: row index (0-based)
    # is_null: True if this row is null, False otherwise
    for idx, is_null in enumerate(mask):
        if is_null and not in_run:  # enter a new run
            start_idx = idx
            in_run = True
        elif not is_null and in_run:
            # run ended at previous row (idx - 1)
            spans.append((start_idx, idx - 1))
            in_run = False
    if in_run:  # run reaches the last row of the column
        spans.append((start_idx, len(mask) - 1))

    return spans


def classify_missing_pattern(
    spans: ColRLE,
) -> Literal['single_block', 'multi_block', 'scattered']:
    """Name how the missing rows of a column are laid out.

    Args:
        spans: The column's missing row spans, at least one, e.g.
            [(3, 3), (8, 9)].

    Returns:
        "single_block" for one span, "scattered" when the spans are short
        on average, else "multi_block".
    """
    if len(spans) == 1:
        return 'single_block'
    null_count = sum(end - start + 1 for start, end in spans)
    # classify column range patterns based on average span length
    if null_count / len(spans) <= NULL_SCATTERED_AVG_SPAN_THRESHOLD:
        return 'scattered'
    return 'multi_block'


def mask_ids_by_column(report: MissingValueReport) -> dict[str, list[int]]:
    """Expand the report's spans into the row ids that may be filled.

    solantis_idx is assigned as each row's position in the frame the
    report was built on, so a span index is also that row's solantis_idx.
    The annotation accepts SampleMissingValueReport too, since it
    subclasses this one — pass the report built on the same frame whose
    rows you are matching.

    Args:
        report: Missing value report for the target dataset.

    Returns:
        The solantis_idx values that are missing, keyed by column name.
        Columns with no missing values are absent.
    """
    return {
        # expand each inclusive (start, end) span into its row ids
        col.name: [
            row_idx
            for start_row, end_row in col.spans
            for row_idx in range(start_row, end_row + 1)
        ]
        for col in report.columns
    }


def list_missing_cells(report: MissingValueReport) -> pl.LazyFrame:
    """List every missing cell of the dataset with its column and row.

    Expands the report's spans inside polars, so no Python list holds every
    cell of a large dataset.

    Args:
        report: Missing value report for the target dataset, whose columns
            hold their missing cells as inclusive spans of solantis_idx.

    Returns:
        One row per missing cell, e.g. for the spans (0, 1) of `price` and
        (1, 1) of `city`:

            column | solantis_idx
            price  | 0
            price  | 1
            city   | 1

        No rows when nothing is missing.
    """
    # one row per span with its column and its first and last solantis_idx
    spans_lf = pl.LazyFrame(
        {
            'column': [col.name for col in report.columns for _ in col.spans],
            'start': [
                start for col in report.columns for start, _ in col.spans
            ],
            'end': [end for col in report.columns for _, end in col.spans],
        },
        schema={'column': pl.String, 'start': pl.Int64, 'end': pl.Int64},
    )
    # each span becomes one row per solantis_idx it covers, its end included
    return spans_lf.select(
        'column',
        pl.int_ranges('start', pl.col('end') + 1).alias('solantis_idx'),
    ).explode('solantis_idx', empty_as_null=False)


def restore_cells_not_in_mask(
    baseline: pl.DataFrame,
    recovered: pl.DataFrame,
    report: MissingValueReport,
) -> tuple[pl.DataFrame, dict[str, int]]:
    """Put back any cell that changed but was never missing.

    A backstop for the reset the step merge already applies, so a
    non-zero count means a cell got through that path.

    Args:
        baseline: Pre-recovery frame, including solantis_idx.
        recovered: Frame after the recovery steps ran.
        report: Missing value report defining which cells may be filled.

    Returns:
        The corrected frame, and how many cells were restored per column.
        Columns where nothing was restored are absent.
    """
    mask_ids = mask_ids_by_column(report)
    common_cols = [
        col
        for col in baseline.columns
        if col in recovered.columns
        and col != 'solantis_idx'
        # a changed dtype cannot be compared or restored cell by cell;
        # the merge reset is the guard for those
        and baseline[col].dtype == recovered[col].dtype
    ]
    if not common_cols:
        return recovered, {}

    base_cols = baseline.select(['solantis_idx', *common_cols]).rename(
        {col: f'__base_{col}' for col in common_cols}
    )
    joined = recovered.join(
        base_cols, on='solantis_idx', how='left', validate='1:1'
    )

    fillable = {
        col: pl.col('solantis_idx').is_in(mask_ids.get(col, []))
        for col in common_cols
    }
    # changed cells outside the mask. ne_missing so a null on either side
    # still counts as a difference
    reverted = {
        col: ~fillable[col] & pl.col(col).ne_missing(pl.col(f'__base_{col}'))
        for col in common_cols
    }
    counts = joined.select(
        [expr.sum().alias(col) for col, expr in reverted.items()]
    ).row(0, named=True)

    restored = joined.with_columns(
        [
            pl.when(fillable[col])
            .then(pl.col(col))
            .otherwise(pl.col(f'__base_{col}'))
            .alias(col)
            for col in common_cols
        ]
    ).drop([f'__base_{col}' for col in common_cols])

    return restored, {col: n for col, n in counts.items() if n}


def build_null_report(lazy_frame: pl.LazyFrame) -> MissingValueReport:
    """Build a null report for the target dataset

    A cell counts as missing when it holds a typed null; blank and
    whitespace-only strings are converted to null at ingest.

    Args:
        lazy_frame: Target dataset. Only the null bitmask is materialized,
            one boolean column per data column.

    Returns:
        MissingValueReport with per-column null summaries sorted by null_count
        descending.
    """
    data_cols = [
        name
        for name in lazy_frame.collect_schema().names()
        if name != 'solantis_idx'
    ]
    n_cols = len(data_cols)

    # detect typed nulls; collects one boolean column per data column
    null_frame = lazy_frame.select(
        pl.col(name).is_null().alias(name) for name in data_cols
    ).collect()
    n_rows = null_frame.height

    # handle empty dataframe
    if n_rows == 0:
        return MissingValueReport(
            n_rows=0,
            n_cols=n_cols,
            null_count=0,
            null_pct='0.0%',
            rows_with_nulls=[],
            columns=[],
        )

    col_reports: list[ColMissingReport] = []
    all_spans: list[tuple[int, int]] = []

    for col in data_cols:
        null_mask = null_frame[col]

        # if no nulls found, skip column
        if not null_mask.any():
            continue

        # build RLE mask with all missing values in the column
        spans = _build_rle_mask(null_mask)

        # compute the number of nulls and percentage of nulls in the column
        null_count = sum(end - start + 1 for start, end in spans)
        null_pct = f'{null_count / n_rows * 100:.1f}%'

        # add column report to the list of reports
        col_reports.append(
            ColMissingReport(
                name=col,
                null_count=null_count,
                null_pct=null_pct,
                pattern=classify_missing_pattern(spans),
                spans=spans,
            )
        )
        # add all spans to the list of all spans
        all_spans.extend(spans)

    # sort columns by null count descending - helps LLM prioritize
    col_reports.sort(key=lambda c: c.null_count, reverse=True)

    # compute total dataset null count and percentage
    total_null_count = sum(c.null_count for c in col_reports)
    total_cells = n_rows * n_cols
    dataset_null_pct = (
        f'{total_null_count / total_cells * 100:.2f}%'
        if total_cells > 0
        else '0.00%'
    )

    return MissingValueReport(
        n_rows=n_rows,
        n_cols=n_cols,
        null_count=total_null_count,
        null_pct=dataset_null_pct,
        rows_with_nulls=_merge_spans(all_spans),
        columns=col_reports,
    )


# ------------------------------------------------------------
# Summary of the report for LLM prompts:
# ------------------------------------------------------------


def summarize_missing_value_report(
    report: MissingValueReport,
    target_columns: Optional[list[str]] = None,
) -> MissingValueReportSummary:
    """Shorten the missing value report for an LLM prompt.

    Keeps the counts, percentage and pattern of each column, and names the
    columns that are missing in exactly the same rows. Drops the row
    positions, so the summary stays the same size however big the data.
    Reads only the report and scans no data.

    Args:
        report: The missing value report of the target dataset.
        target_columns: The columns to cover, e.g. a step's target columns
            ["unit_price", "quantity"], or None for all columns of the
            report. `null_count` and `null_pct` cover only these columns,
            and a given column with no missing values is not listed.

    Returns:
        The summary, e.g. MissingValueReportSummary(n_rows=1125, n_cols=24,
        null_count=7276, null_pct="26.95%", rows_with_nulls_count=1125,
        columns=[ColMissingSummary(name="market_value", null_count=89,
        null_pct="7.9%", pattern="multi_block",
        missing_together_with=["price_date"]), ...]).
    """
    # keep every column of the report, or only the target columns
    col_reports = [
        col
        for col in report.columns
        if target_columns is None or col.name in target_columns
    ]
    covered_cols_count = (
        report.n_cols if target_columns is None else len(target_columns)
    )

    # build one summary row per column, copying its numbers from the report
    col_summaries = [
        ColMissingSummary(
            name=col.name,
            null_count=col.null_count,
            null_pct=col.null_pct,
            pattern=col.pattern,
            # the other columns whose spans are identical, so they are
            # missing in exactly the same rows
            missing_together_with=[
                other.name
                for other in col_reports
                if other.name != col.name and other.spans == col.spans
            ],
        )
        for col in col_reports
    ]

    # missing cells and their share of the covered columns' cells
    null_count = sum(col.null_count for col in col_reports)
    total_cells = report.n_rows * covered_cols_count
    null_pct = (
        f'{null_count / total_cells * 100:.2f}%' if total_cells else '0.00%'
    )
    # find the rows with at least one missing value in the covered columns
    if target_columns is None:
        # the report already merged the spans of all columns
        row_spans = report.rows_with_nulls
    else:
        # collect the target columns' spans into one new list, since
        # _merge_spans sorts its input in place
        covered_spans = []
        for col in col_reports:
            covered_spans.extend(col.spans)
        row_spans = _merge_spans(covered_spans)
    rows_with_nulls_count = sum(end - start + 1 for start, end in row_spans)

    return MissingValueReportSummary(
        n_rows=report.n_rows,
        n_cols=report.n_cols,
        null_count=null_count,
        null_pct=null_pct,
        rows_with_nulls_count=rows_with_nulls_count,
        columns=col_summaries,
    )


def render_missing_value_summary(
    summary: MissingValueReportSummary,
    target_columns: Optional[list[str]] = None,
) -> str:
    """Write the missing value summary as a header line and a markdown table.

    Args:
        summary: The summary from summarize_missing_value_report.
        target_columns: The step's target columns the summary covers, or
            None when it covers all columns.

    Returns:
        A header line, then a markdown table with one row per column that
        has missing values, e.g.

        The target dataset has 1,125 rows, 24 columns and 27,000 cells.
        7,276 cells (26.95%) are missing. Missing values are spread over
        1,125 rows.
        ...
        | market_value | 89 | 7.9% | multi_block | price_date |
        | position_notes | 1,110 | 98.7% | multi_block |  |
    """
    total_cells = summary.n_rows * summary.n_cols
    dataset_sentence = (
        f'The target dataset has {summary.n_rows:,} rows, '
        f'{summary.n_cols} columns and {total_cells:,} cells.'
    )
    # the engineer's notebook covers only the step's target columns, the
    # planner's prompt covers all columns of the target dataset
    if target_columns is not None:
        step_cells = summary.n_rows * len(target_columns)
        missing_sentence = (
            f"This step's {len(target_columns)} target columns have "
            f'{step_cells:,} cells, of which {summary.null_count:,} '
            f'({summary.null_pct}) are missing.'
        )
    else:
        missing_sentence = (
            f'{summary.null_count:,} cells ({summary.null_pct}) are missing.'
        )
    rows_sentence = (
        f'Missing values are spread over '
        f'{summary.rows_with_nulls_count:,} rows.'
    )
    lines = [
        f'{dataset_sentence} {missing_sentence} {rows_sentence}',
        '',
        '| column | missing count | missing % | missingness pattern '
        '| missing in exactly the same rows as |',
        '|---|---|---|---|---|',
    ]
    # write one table row per column with missing values
    for col in summary.columns:
        missing_together = ', '.join(col.missing_together_with)
        lines.append(
            f'| {col.name} | {col.null_count:,} | {col.null_pct} '
            f'| {col.pattern} | {missing_together} |'
        )
    return '\n'.join(lines)


def format_missing_value_summary(
    report: MissingValueReport,
    target_columns: Optional[list[str]] = None,
) -> str:
    """Summarize the missing value report and write it as markdown.

    Args:
        report: The missing value report of the target dataset.
        target_columns: The columns to cover, or None for all columns.

    Returns:
        The markdown from render_missing_value_summary.
    """
    summary = summarize_missing_value_report(report, target_columns)
    return render_missing_value_summary(summary, target_columns)
