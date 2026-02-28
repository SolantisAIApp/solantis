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
    ColMissingReport,
    ColRLE,
    MissingValueReport,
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
    """Convert a boolean mask to a run‑length encoding list of (start, length).

    Mask is a Polars boolean Series, return value describes null sequences in a
    column.
    """
    spans: ColRLE = []
    in_run = False
    start_idx = 0

    for idx, is_null in enumerate(mask):
        if is_null and not in_run:  # enter a new run
            start_idx = idx
            in_run = True
        elif not is_null and in_run:
            spans.append(
                (start_idx, idx - start_idx)
            )  # append start idx, length
            in_run = False
    if in_run:  # run reaches last row
        spans.append((start_idx, len(mask) - start_idx))

    return spans


def _compute_column_null_profile(
    col_series: pl.Series, marker_set: Set[str]
) -> Tuple[Dict[str, ColRLE], int]:
    """For a given Polars Series, return a dict mapping each marker to a list of
    (start_row, end_row) spans and the total count of marker occurrences.

    Returns {'marker': [(start, end), …],'marker': [(start, end), …], …}, null
    count
    """
    # warn if a Struct or List column is found
    # might have nulls but can not be detected this way
    if col_series.dtype in (pl.Struct, pl.List):
        log.warning(
            "Skipping column %r with dtype %s: can't reliably detect string markers",  # noqa: E501
            col_series.name,
            col_series.dtype,
        )
        return {}, 0

    # if every cell is empty or null cast to float and set value none
    # Polars would infer column dtype as Null, disabling downstream processing
    if col_series.null_count() == col_series.len():
        col_series = pl.Series(
            col_series.name, [None] * col_series.len(), dtype=pl.Float64
        )

    # initiate dictionary of rles by marker and total_nulls variable
    spans_by_marker: Dict[str, ColRLE] = {}
    total_nulls: int = 0

    # count true nulls and add to total nulls
    null_mask = col_series.is_null()  # get boolean series of true nulls
    if null_mask.any():
        # add rows with nulls to profile
        spans_by_marker['<NULL>'] = _build_rle_mask(null_mask)
        total_nulls += int(null_mask.sum())

    # cast all columns to lowercase string for missing value check
    # works for all primitives, markers can be detected since also strings
    # trims leading/trailing whitespace, lowercases, and replaces runs of
    # whitespace (space, tab, newline, carriage return) with a single space
    str_col = as_normalized_str_series(col_series)

    # fast exit if no marker at all and no true nulls at all
    if str_col.is_in(marker_set).sum() == 0 and total_nulls == 0:
        return {}, 0

    # check column for all markers in the marker set,
    # add rows to rle if nulls found in column
    for marker in marker_set:
        mask = (
            str_col == marker
        )  # returns True or False for each value in series
        if mask.any():
            rle = _build_rle_mask(mask)
            # construct dictionary to store in state
            spans_by_marker[marker] = rle
            # compute total nulls in columns to store in state
            total_nulls += int(mask.sum())

    return spans_by_marker, total_nulls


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
    # get number of total rows
    n_rows = df.height
    n_cols = df.width

    # initialize dictionary of column level reports
    col_reports: Dict[str, ColMissingReport] = {}
    dataset_spans: List[
        Tuple[int, int]
    ] = []  # all rows that have nulls in any columns

    # track markers present in dataset
    dataset_markers: Set[str] = set()

    # compute column metrics and build column dictionary
    for col in df.columns:
        # skip columns that are irrelevant for missing value profiling
        # this includes the horizon_id column
        if excluded_columns and col in excluded_columns:
            continue

        # get the RLE of null rows and total nulls for column
        (spans_by_marker, col_nulls) = _compute_column_null_profile(
            df[col], marker_set
        )

        # collect list of markers in this columnn
        dataset_markers.update(spans_by_marker.keys())

        # handle zero missing values
        if col_nulls == 0:
            # create empty missing value report structure
            col_reports[col] = ColMissingReport(
                raw_dtype=str(df[col].dtype),
                null_count=0,
                null_pct=0.0,
                first_null_row=None,
                last_null_row=None,
                rle_by_marker={},
            )
            continue
        # flatten per column lists of spans into single list of spans
        flat_spans = [
            span
            for spans in spans_by_marker.values()  # each list of spans
            for span in spans  # each span
        ]
        first_row = min(
            span[0] for span in flat_spans
        )  # smallest start index in tuple

        # to compute last row convert run lengths to row index (start + length - 1) # noqa: E501
        last_row = max(start + length - 1 for start, length in flat_spans)

        # build the per column report
        col_reports[col] = ColMissingReport(
            raw_dtype=str(df[col].dtype),
            null_count=col_nulls,
            null_pct=col_nulls / n_rows,
            first_null_row=first_row,
            last_null_row=last_row,
            rle_by_marker=spans_by_marker,
        )
        # add column spans to dataset spans as (start, end)
        dataset_spans.extend(
            [(start, start + length - 1) for start, length in flat_spans]
        )

    # construct dataset report values - add column spans without overlaps
    rows_with_nulls = _merge_spans(dataset_spans)

    total_nulls = sum(col.null_count for col in col_reports.values())
    null_pct = total_nulls / n_rows if n_rows > 0 else 0.0

    #

    # retrieve dataset markers for safe and maybe subsets from constants
    # and add <NULL> marker for true nulls
    safe_markers = sorted(
        (
            dataset_markers & HIGH_CONFIDENCE_NULL_MARKERS
        )  # keep markers in dataset and in safe nulls list
        | (
            {'<NULL>'} if '<NULL>' in dataset_markers else set()
        )  # add <NULL> marker if true nulls are present in dataset
    )

    maybe_markers = sorted(dataset_markers & AMBIGUOUS_NULL_MARKERS)

    # build and return the missing values report
    return MissingValueReport(
        n_rows=n_rows,
        n_cols=n_cols,
        markers_used=sorted(dataset_markers),
        safe_markers=safe_markers,  # markers in the dataset
        maybe_markers=maybe_markers,  # markers in the dataset
        null_count=total_nulls,
        null_pct=null_pct,
        rows_with_nulls=rows_with_nulls,
        columns=col_reports,
    )
