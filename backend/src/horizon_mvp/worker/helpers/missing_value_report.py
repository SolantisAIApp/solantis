import logging
from pathlib import Path
from typing import Dict, List, Set, Tuple

import polars as pl

from horizon_mvp.worker.constants import (
    AMBIGUOUS_NULL_MARKERS,
    HIGH_CONFIDENCE_NULL_MARKERS,
)
from horizon_mvp.worker.helpers.sanitize import as_normalized_str_series
from horizon_mvp.worker.schemas.state import (
    ColRLE,
    MarkerColMissingReport,
    MarkerNullReport,
    MissingValueReport,
    TypedColMissingReport,
    TypedNullReport,
)

log = logging.getLogger('horizon.graph')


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
    # is_null: True if this row is null/matches a marker, False otherwise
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


def _compute_column_null_profile(
    col_series: pl.Series, marker_set: Set[str]
) -> Tuple[Dict[str, ColRLE], Dict[str, ColRLE], int, int]:
    """Profile a column for both typed nulls and string marker nulls.

    Returns:
        rle_by_type: spans for typed nulls, keyed by 'null' or 'nan'
        rle_by_marker: spans for string marker nulls, keyed by marker
        typed_count: total typed null cells (null + nan)
        marker_count: total string marker null cells
    """
    # warn if a Struct or List column is found
    # might have nulls but can not be detected this way
    if col_series.dtype in (pl.Struct, pl.List):
        log.warning(
            "Skipping column %r with dtype %s: can't reliably detect string markers",  # noqa: E501
            col_series.name,
            col_series.dtype,
        )
        return {}, {}, 0, 0

    # if every cell is empty or null cast to float and set value none
    # Polars would infer column dtype as Null, disabling downstream processing
    if col_series.null_count() == col_series.len():
        col_series = pl.Series(
            col_series.name, [None] * col_series.len(), dtype=pl.Float64
        )

    rle_by_type: Dict[str, ColRLE] = {}
    rle_by_marker: Dict[str, ColRLE] = {}
    typed_count: int = 0
    marker_count: int = 0

    # detect true Polars nulls via null bitmask
    null_mask = col_series.is_null()
    if null_mask.any():
        rle_by_type['null'] = _build_rle_mask(null_mask)
        typed_count += int(null_mask.sum())

    # detect NaN in float columns — NaN is not null in Polars,
    # requires explicit is_nan() check on Float32/Float64 only
    if col_series.dtype in (pl.Float32, pl.Float64):
        nan_mask = col_series.is_nan()
        if nan_mask.any():
            rle_by_type['nan'] = _build_rle_mask(nan_mask)
            typed_count += int(nan_mask.sum())

    # cast all columns to lowercase string for missing value check
    # works for all primitives, markers can be detected since also strings
    # trims leading/trailing whitespace, lowercases, and replaces runs of
    # whitespace (space, tab, newline, carriage return) with a single space
    str_col = as_normalized_str_series(col_series)

    # fast exit if no string markers and no typed nulls
    if str_col.is_in(marker_set).sum() == 0 and typed_count == 0:
        return {}, {}, 0, 0

    # check column for all markers in the marker set,
    # add rows to rle if nulls found in column
    for marker in marker_set:
        # boolean Series: True where normalized cell value matches
        # the marker, False where it does not
        mask = str_col == marker
        if mask.any():
            rle_by_marker[marker] = _build_rle_mask(mask)
            marker_count += int(mask.sum())

    return rle_by_type, rle_by_marker, typed_count, marker_count


def create_missing_value_report(
    tmp_path: Path,
    marker_list: List[str],  # marker list is full list of markers in config
    excluded_columns: set[str] | None = {'horizon_id'},
) -> MissingValueReport:
    """Scan Parquet file and create missing value report according to Pydantic
    structure."""
    # standardize markers: lowercase, strip, collapse internal whitespace.
    # markers in constants are already clean, but this guards against
    # a badly formatted marker being added to the list in the future.
    marker_set = {' '.join(m.lower().split()) for m in marker_list}

    # read in the raw data
    df = pl.read_parquet(tmp_path)
    n_rows = df.height
    n_cols = df.width

    # total cells used as denominator for dataset-level null_pct —
    # missing cells are counted per cell, not per row
    total_cells = n_rows * n_cols

    # per-column report accumulators — typed and marker kept separate
    typed_col_reports: Dict[str, TypedColMissingReport] = {}
    marker_col_reports: Dict[str, MarkerColMissingReport] = {}

    # dataset-level span accumulators — used to compute rows_with_nulls
    typed_dataset_spans: List[Tuple[int, int]] = []
    marker_dataset_spans: List[Tuple[int, int]] = []

    # running totals across all columns
    typed_total_nulls: int = 0
    marker_total_nulls: int = 0

    # track which string markers appear anywhere in the dataset
    dataset_markers: Set[str] = set()

    for col in df.columns:
        # skip columns that are irrelevant for missing value profiling
        # this includes the horizon_id column
        if excluded_columns and col in excluded_columns:
            continue

        rle_by_type, rle_by_marker, typed_count, marker_count = (
            _compute_column_null_profile(df[col], marker_set)
        )

        dataset_markers.update(rle_by_marker.keys())

        # --- typed null column report ---
        if typed_count > 0:
            # flatten rle_by_type — a dict of {type_key: [(start, length),...]}
            # — into a single list of all spans across 'null' and 'nan' keys,
            # so we can compute first/last null row and accumulate
            # dataset-level spans across all type keys
            typed_flat = [
                span for spans in rle_by_type.values() for span in spans
            ]
            # first null row: smallest start index across all spans
            typed_first = min(s[0] for s in typed_flat)
            # last null row: largest end index across all spans
            typed_last = max(end for _, end in typed_flat)
            # spans are already (start, end) — extend dataset accumulator
            typed_dataset_spans.extend(typed_flat)
        else:
            typed_first = None
            typed_last = None

        typed_total_nulls += typed_count
        typed_col_reports[col] = TypedColMissingReport(
            raw_dtype=str(df[col].dtype),
            null_count=typed_count,
            # column-level pct: nulls in this column / cells in this column
            # (n_rows); contrast with dataset-level pct which divides by
            # total_cells (n_rows * n_cols) across all columns
            null_pct=typed_count / n_rows if n_rows > 0 else 0.0,
            first_null_row=typed_first,
            last_null_row=typed_last,
            rle_by_type=rle_by_type,
        )

        # --- marker null column report ---
        if marker_count > 0:
            # flatten rle_by_marker — a dict of {marker: [(start, length),...]}
            # — into a single list of all spans across all markers,
            # so we can compute first/last null row and accumulate
            # dataset-level spans across all markers
            marker_flat = [
                span for spans in rle_by_marker.values() for span in spans
            ]
            # first null row: smallest start index across all spans
            marker_first = min(s[0] for s in marker_flat)
            # last null row: largest end index across all spans
            marker_last = max(end for _, end in marker_flat)
            # spans are already (start, end) — extend dataset accumulator
            marker_dataset_spans.extend(marker_flat)
        else:
            marker_first = None
            marker_last = None

        marker_total_nulls += marker_count
        marker_col_reports[col] = MarkerColMissingReport(
            raw_dtype=str(df[col].dtype),
            null_count=marker_count,
            # column-level pct: nulls in this column / cells in this column
            # (n_rows); contrast with dataset-level pct which divides by
            # total_cells (n_rows * n_cols) across all columns
            null_pct=marker_count / n_rows if n_rows > 0 else 0.0,
            first_null_row=marker_first,
            last_null_row=marker_last,
            rle_by_marker=rle_by_marker,
        )

    # retrieve dataset markers for high confidence and ambiguous subsets
    high_confidence_markers = sorted(
        dataset_markers & HIGH_CONFIDENCE_NULL_MARKERS
    )
    ambiguous_markers = sorted(dataset_markers & AMBIGUOUS_NULL_MARKERS)

    return MissingValueReport(
        n_rows=n_rows,
        n_cols=n_cols,
        typed_null_report=TypedNullReport(
            null_count=typed_total_nulls,
            # dataset-level pct: total null cells / all cells (n_rows * n_cols)
            null_pct=(
                typed_total_nulls / total_cells if total_cells > 0 else 0.0
            ),
            rows_with_nulls=_merge_spans(typed_dataset_spans),
            columns=typed_col_reports,
        ),
        marker_null_report=MarkerNullReport(
            null_count=marker_total_nulls,
            # dataset-level pct: total null cells / all cells (n_rows * n_cols)
            null_pct=(
                marker_total_nulls / total_cells if total_cells > 0 else 0.0
            ),
            markers_used=sorted(dataset_markers),
            high_confidence_markers=high_confidence_markers,
            ambiguous_markers=ambiguous_markers,
            rows_with_nulls=_merge_spans(marker_dataset_spans),
            columns=marker_col_reports,
        ),
    )
