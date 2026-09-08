import logging
from typing import List, Literal, Tuple

import polars as pl

from solantis_mvp.worker.constants import (
    NULL_SCATTERED_AVG_SPAN_THRESHOLD,
)
from solantis_mvp.worker.schemas.null_reports import (
    ColMissingReport,
    ColRLE,
    MissingValueReport,
)

log = logging.getLogger('horizon.graph')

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

        # classify column range patterns based on average span length
        pattern: Literal['single_block', 'multi_block', 'scattered']
        if len(spans) == 1:
            pattern = 'single_block'
        elif null_count / len(spans) <= NULL_SCATTERED_AVG_SPAN_THRESHOLD:
            pattern = 'scattered'
        else:
            pattern = 'multi_block'

        # add column report to the list of reports
        col_reports.append(
            ColMissingReport(
                name=col,
                null_count=null_count,
                null_pct=null_pct,
                pattern=pattern,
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
