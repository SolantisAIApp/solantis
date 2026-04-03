import logging
from pathlib import Path
from typing import Dict, List, Literal, Set, Tuple

import polars as pl

from solantis_mvp.worker.constants import (
    AMBIGUOUS_NULL_MARKERS,
    HIGH_CONFIDENCE_NULL_MARKERS,
    PROFILER_MARKER_ROWS_AMBIGUOUS,
    PROFILER_MARKER_ROWS_COMPRESSED,
    PROFILER_MARKER_ROWS_HIGH_CONF,
    PROFILER_MARKER_SAMPLE_COMPRESS_THRESHOLD,
    WORKFLOW_NULL_SCATTERED_AVG_SPAN_THRESHOLD,
)
from solantis_mvp.worker.helpers.sanitize import as_normalized_str_series
from solantis_mvp.worker.schemas.profiler_models import (
    ColumnInfo,
    ColumnMarkerPairExploration,
    MarkerRowSample,
    NullCandidateProfiles,
)
from solantis_mvp.worker.schemas.state import (
    ColRLE,
    MarkerColMissingReport,
    MarkerNullReport,
    MissingValueReport,
    TypedColMissingReport,
    TypedNullReport,
    ValidatedMarkerNullReport,
    ValidatedMissingValueReport,
    WorkflowColNullReport,
    WorkflowNullReport,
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
        if marker == 'nan' and col_series.dtype in (pl.Float32, pl.Float64):
            # Float IEEE NaN stringifies to "nan" but is already counted in
            # rle_by_type['nan']; do not double-count as a string marker.
            mask = mask & ~col_series.is_nan()
        if mask.any():
            rle_by_marker[marker] = _build_rle_mask(mask)
            marker_count += int(mask.sum())

    return rle_by_type, rle_by_marker, typed_count, marker_count


def create_missing_value_report(
    tmp_path: Path,
    marker_list: List[str],  # marker list is full list of markers in config
    excluded_columns: set[str] | None = None,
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


# ------------------------------------------------------------
# Methods used by the profiler node:
# ------------------------------------------------------------


def _spread_sample(indices: list[int], n: int) -> list[int]:
    # return all indices if already within the sample cap
    if len(indices) <= n:
        return indices
    # divide the index list into n equal-width buckets and pick one
    # index per bucket — ensures the sample spans the full range of
    # marker occurrences rather than clustering at the start
    step = len(indices) / n
    return [indices[int(i * step)] for i in range(n)]


def build_null_candidate_profiles(
    df: pl.DataFrame,
    report: MarkerNullReport,
) -> str:
    """Build exploration data for every (column, marker) pair in the report.

    Returns a JSON string validated against NullCandidateProfiles.
    Called by the profiler node before LLM invocation.
    """
    n_rows = len(df)
    n_cols = df.width
    num_pairs = sum(
        len(col_report.rle_by_marker) for col_report in report.columns.values()
    )
    pair_col_product = num_pairs * n_cols
    # Large JSON → Haiku TPM pressure; cap rows per pair when pair×cols is high.
    compress = pair_col_product >= PROFILER_MARKER_SAMPLE_COMPRESS_THRESHOLD
    if compress:
        log.info(
            'profiler null-candidate compress: num_pairs=%s n_cols=%s '
            'product=%s >= %s — %s rows per (column, marker) pair',
            num_pairs,
            n_cols,
            pair_col_product,
            PROFILER_MARKER_SAMPLE_COMPRESS_THRESHOLD,
            PROFILER_MARKER_ROWS_COMPRESSED,
        )

    column_marker_pairs: list[ColumnMarkerPairExploration] = []
    columns: Dict[str, ColumnInfo] = {}

    for col, col_report in report.columns.items():
        for marker, spans in col_report.rle_by_marker.items():
            if compress:
                n = PROFILER_MARKER_ROWS_COMPRESSED
            else:
                # high-confidence: fewer samples; ambiguous: more context
                n = (
                    PROFILER_MARKER_ROWS_HIGH_CONF
                    if marker in report.high_confidence_markers
                    else PROFILER_MARKER_ROWS_AMBIGUOUS
                )

            all_indices: list[int] = []
            span_lengths: list[int] = []
            for start, end in spans:
                # expand each RLE span into individual row indices so we
                # can sample uniformly across all marker occurrences
                all_indices.extend(range(start, end + 1))
                # spans are inclusive on both ends, so length = end - start + 1
                span_lengths.append(end - start + 1)

            # total rows where this marker appears in this column
            per_marker_null_count = sum(span_lengths)
            sampled = _spread_sample(all_indices, n)
            rows = df[sampled].to_dicts()

            column_marker_pairs.append(
                ColumnMarkerPairExploration(
                    column_name=col,
                    marker_string=marker,
                    null_count=per_marker_null_count,
                    null_pct=(
                        per_marker_null_count / n_rows if n_rows > 0 else 0.0
                    ),
                    span_count=len(spans),
                    max_span_length=max(span_lengths),
                    is_high_confidence=marker in report.high_confidence_markers,
                    marker_rows_sample=[
                        MarkerRowSample(row_index=idx, row=row)
                        for idx, row in zip(sampled, rows)
                    ],
                )
            )

    for col, col_report in report.columns.items():
        col_markers = list(col_report.rle_by_marker.keys())
        # Exclude marker rows so the LLM sees the real value distribution;
        # value_counts below are sorted by frequency (most common first).
        # Markers are string keys from profiling, which matched cells via
        # as_normalized_str_series — not pl.col().is_in on raw dtypes (e.g.
        # Float64 vs List(String) raises in Polars).
        normalized = as_normalized_str_series(df[col])
        top_non_marker_values = (
            df.filter(~normalized.is_in(col_markers))
            .select(pl.col(col).drop_nulls())[col]
            .value_counts(sort=True)
            .head(10)
            .get_column(col)
            .to_list()
        )
        columns[col] = ColumnInfo(top_non_marker_values=top_non_marker_values)

    return NullCandidateProfiles(
        column_marker_pairs=column_marker_pairs,
        columns=columns,
    ).model_dump_json()


def build_validated_report(
    report: MissingValueReport,
    confirmed_pairs: set[tuple[str, str]],
) -> ValidatedMissingValueReport:
    """Reconstruct MissingValueReport keeping only LLM-confirmed markers.

    Args:
        report: raw MissingValueReport from load_null_profiler
        confirmed_pairs: (column_name, marker_string) pairs the LLM
            classified as genuine null indicators

    Returns:
        ValidatedMissingValueReport with marker_null_report filtered to
        confirmed pairs and all aggregate stats recomputed.
    """
    n_rows = report.n_rows
    total_cells = n_rows * report.n_cols

    validated_col_reports: Dict[str, MarkerColMissingReport] = {}
    dataset_marker_spans: List[Tuple[int, int]] = []
    dataset_marker_null_count = 0
    confirmed_marker_strings: Set[str] = set()  # set so no duplicates

    for column_name, column_report in report.marker_null_report.columns.items():
        # keep only spans for markers the LLM confirmed as null indicators
        confirmed_rle: Dict[str, ColRLE] = {
            marker_string: spans
            for marker_string, spans in column_report.rle_by_marker.items()
            # recompute column rles only from confirmed (col, marker) pairs
            if (column_name, marker_string) in confirmed_pairs
        }
        if not confirmed_rle:
            continue
        # add all confirmed markers to the set of markers used
        confirmed_marker_strings.update(confirmed_rle.keys())
        # flatten all confirmed spans to recompute column-level stats
        confirmed_column_spans: List[Tuple[int, int]] = [
            span for spans in confirmed_rle.values() for span in spans
        ]
        # spans are inclusive on both ends, so length = end - start + 1
        column_null_count = sum(
            end - start + 1 for start, end in confirmed_column_spans
        )
        # append confirmed column spans to the dataset-level spans
        dataset_marker_spans.extend(confirmed_column_spans)
        # add all validated column nulls to the dataset-level total
        dataset_marker_null_count += column_null_count

        validated_col_reports[column_name] = MarkerColMissingReport(
            raw_dtype=column_report.raw_dtype,
            null_count=column_null_count,
            null_pct=column_null_count / n_rows if n_rows > 0 else 0.0,
            first_null_row=min(start for start, _ in confirmed_column_spans),
            last_null_row=max(end for _, end in confirmed_column_spans),
            rle_by_marker=confirmed_rle,
        )

    # validates the report against the Pydantic schema
    return ValidatedMissingValueReport(
        n_rows=n_rows,
        n_cols=report.n_cols,
        typed_null_report=report.typed_null_report,
        marker_null_report=ValidatedMarkerNullReport(
            null_count=dataset_marker_null_count,
            null_pct=(
                dataset_marker_null_count / total_cells
                if total_cells > 0
                else 0.0
            ),
            markers_used=sorted(confirmed_marker_strings),
            rows_with_nulls=_merge_spans(dataset_marker_spans),
            columns=validated_col_reports,
        ),
    )


def build_workflow_null_report(df: pl.DataFrame) -> WorkflowNullReport:
    """Build a null report for the pre-processed working target dataset

    Args:
        df: Dataframe where all missing markers as converted to typed nulls

    Returns:
        WorkflowNullReport with per-column null summaries sorted by null_count
        descending.
    """
    n_rows = df.height
    n_cols = df.width - (1 if 'solantis_id' in df.columns else 0)

    # handle empty dataframe
    if n_rows == 0:
        return WorkflowNullReport(
            n_rows=0,
            n_cols=n_cols,
            null_count=0,
            null_pct='0.0%',
            rows_with_nulls=[],
            columns=[],
        )

    col_reports: list[WorkflowColNullReport] = []
    all_spans: list[tuple[int, int]] = []

    for col in df.columns:
        if col == 'solantis_id':
            continue

        # detect typed nulls and NaN in float columns and create a boolean mask
        null_mask = df[col].is_null()
        if df[col].dtype in (pl.Float32, pl.Float64):
            null_mask = null_mask | df[col].is_nan()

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
        elif (
            null_count / len(spans)
            <= WORKFLOW_NULL_SCATTERED_AVG_SPAN_THRESHOLD
        ):
            pattern = 'scattered'
        else:
            pattern = 'multi_block'

        # add column report to the list of reports
        col_reports.append(
            WorkflowColNullReport(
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

    return WorkflowNullReport(
        n_rows=n_rows,
        n_cols=n_cols,
        null_count=total_null_count,
        null_pct=dataset_null_pct,
        rows_with_nulls=_merge_spans(all_spans),
        columns=col_reports,
    )
