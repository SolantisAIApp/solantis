import json
import logging
import math
from collections import Counter
from typing import Union

import polars as pl
import tiktoken

from solantis_mvp.worker.constants import (
    JSON_SAMPLE_MAX_TOKENS,
    JSON_SAMPLE_ROWS,
    JSON_SAMPLE_STRING_TRUNCATE_LENGTH,
    DatasetSizeCategory,
)
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.null_reports import (
    AlignedNullReport,
    ValidatedMissingValueReport,
)

log = logging.getLogger('horizon.graph')

SAMPLE_SIZE_RULES = {
    'text_heavy': (
        {'min_rows': 0, 'max_rows': 151, 'target_rows': 'all_rows'},
        {'min_rows': 151, 'max_rows': 5_000, 'target_rows': 150},
        {'min_rows': 5_000, 'max_rows': None, 'target_rows': 300},
    ),
    'wide': (
        {'min_rows': 0, 'max_rows': 201, 'target_rows': 'all_rows'},
        {'min_rows': 201, 'max_rows': 5_000, 'target_rows': 200},
        {'min_rows': 5_000, 'max_rows': None, 'target_rows': 350},
    ),
    'narrow_medium': (
        {'min_rows': 0, 'max_rows': 301, 'target_rows': 'all_rows'},
        {'min_rows': 301, 'max_rows': 5_000, 'target_rows': 300},
        {'min_rows': 5_000, 'max_rows': None, 'target_rows': 450},
    ),
}

SAMPLE_COMPOSITION_PCTS = {
    'row_pattern_rows': 0.40,
    'range_pattern_rows': 0.20,
    'edge_case_rows': 0.20,
}

ROW_PATTERN_SAMPLE_SPLIT = {
    'common_patterns': 0.30,
    'rare_patterns': 0.30,
    'diverse_patterns': 0.40,
}

EDGE_CASE_SAMPLE_SPLIT = {
    'almost_empty_rows': 0.40,
    'rare_missingness_combination_rows': 0.35,
    'rare_categorical_value_rows': 0.25,
}

MAX_ROWS_PER_MISSINGNESS_TYPE = 3


def _spread_pick(indices: list[int], max_picks: int) -> list[int]:
    """Pick up to max_picks indices spread evenly across the list.

    Selects evenly-spaced positions from indices so the picks represent
    the full range of the input rather than clustering at the start.

    Returns:
        Up to max_picks indices drawn from evenly-spaced positions in
        the input list. Returns the full list if len <= max_picks.
    """
    if len(indices) <= max_picks:
        return indices
    step = len(indices) / max_picks
    return [indices[math.floor(i * step)] for i in range(max_picks)]


def dataset_needs_sampling(
    n_rows: int, is_wide: bool, text_heavy: bool
) -> bool:
    """Return True if the dataset is large enough
    to produce a meaningful sample.

    A dataset that is already at or below the target size for its classification
    gains nothing from sampling — the result would be identical to the input.
    """
    return n_rows > _compute_target_sample_size(n_rows, is_wide, text_heavy)


def _compute_target_sample_size(
    n_rows: int,
    is_wide: bool,
    text_heavy: bool,
) -> int:
    """Determine target row count for the sample.

    Maps dataset classification (text-heavy → wide → narrow/medium) and
    current row count to a target sample size using tiered lookup rules.
    Text-heavy classification takes priority over wide.

    Returns:
        Target number of rows for the sample. Returns n_rows if the dataset
        is small enough to keep in full.
    """
    if text_heavy:
        classification = 'text_heavy'
    elif is_wide:
        classification = 'wide'
    else:
        classification = 'narrow_medium'

    for rule in SAMPLE_SIZE_RULES[classification]:
        min_rows: int = rule['min_rows']  # type: ignore[assignment]
        max_rows: Union[int, None] = rule['max_rows']  # type: ignore[assignment]
        target_rows = rule['target_rows']

        if n_rows >= min_rows and (max_rows is None or n_rows < max_rows):
            if target_rows == 'all_rows':
                return n_rows
            assert isinstance(target_rows, int)
            return target_rows

    return n_rows


def _select_missingness_type_rows(
    report: ValidatedMissingValueReport,
) -> set[int]:
    """Select rows that cover every distinct missingness type.

    A missingness type is a unique (column, null_kind) pair where null_kind
    is either a typed null kind ('null', 'nan') or a marker string (e.g.
    'unknown', 'n/a'). Picks up to a configurable maximum number of rows per
    type, spread across the RLE spans for that type.

    Returns:
        Positional row indices (0-based) covering all distinct missingness
        types found in the report.
    """
    selected_rows: set[int] = set()

    def _pick_from_spans(spans: list[tuple[int, int]]) -> None:
        # one representative per span (midpoint), then spread-pick across spans
        span_representatives = [
            (start_row + end_row) // 2 for start_row, end_row in spans
        ]
        selected_rows.update(
            _spread_pick(span_representatives, MAX_ROWS_PER_MISSINGNESS_TYPE)
        )

    for _col_name, typed_col_report in report.typed_null_report.columns.items():
        for _null_kind, spans in typed_col_report.rle_by_type.items():
            _pick_from_spans(spans)

    marker_cols = report.marker_null_report.columns
    for _col_name, marker_col_report in marker_cols.items():
        for _marker_string, spans in marker_col_report.rle_by_marker.items():
            _pick_from_spans(spans)

    return selected_rows


def _build_row_signatures(
    report: Union[ValidatedMissingValueReport, AlignedNullReport],
) -> tuple[dict[int, frozenset[str]], dict[int, int]]:
    """Expand all column run-length spans from a missing-value report into
    per-row column sets and per-row missing-cell totals.

    Args:
        Either an ``AlignedNullReport`` or a ``ValidatedMissingValueReport``
        (typed spans plus per-marker spans).

    Returns:
        Two parallel mappings keyed by row index: which columns are missing on
        that row, and how many cells are missing on that row. Rows with no
        missings are omitted from both.
    """
    missing_columns_by_row: dict[int, set[str]] = {}

    if isinstance(report, AlignedNullReport):
        # for each row for each column in the report, add the column name to
        # the row's set of missing columns
        for col in report.columns:
            for start_row, end_row in col.spans:
                for row_idx in range(start_row, end_row + 1):
                    if row_idx not in missing_columns_by_row:
                        missing_columns_by_row[row_idx] = set()
                    missing_columns_by_row[row_idx].add(col.name)
    else:
        # working with the ValidatedMissingValueReport where missing values
        # are split into typed nulls and marker nulls
        for (
            col_name,
            typed_col_report,
        ) in report.typed_null_report.columns.items():
            for spans in typed_col_report.rle_by_type.values():
                for start_row, end_row in spans:
                    for row_idx in range(start_row, end_row + 1):
                        if row_idx not in missing_columns_by_row:
                            missing_columns_by_row[row_idx] = set()
                        missing_columns_by_row[row_idx].add(col_name)

        marker_cols = report.marker_null_report.columns
        for col_name, marker_col_report in marker_cols.items():
            for spans in marker_col_report.rle_by_marker.values():
                for start_row, end_row in spans:
                    for row_idx in range(start_row, end_row + 1):
                        if row_idx not in missing_columns_by_row:
                            missing_columns_by_row[row_idx] = set()
                        missing_columns_by_row[row_idx].add(col_name)

    # for each row map the set of missing columns to the row index
    row_signatures = {
        row_idx: frozenset(missing_columns)
        for row_idx, missing_columns in missing_columns_by_row.items()
    }
    # for each row map the number of missing cells (columns) to the row index
    missingness_counts = {
        row_idx: len(missing_columns)
        for row_idx, missing_columns in missing_columns_by_row.items()
    }
    # one tuple of two dicts keyed by row index: missing-column name sets for
    # each row, and missing-cell counts for each row (rows with no
    # missings are omitted).
    return row_signatures, missingness_counts


def _select_row_pattern_rows(
    row_signatures: dict[int, frozenset[str]],
    excluded_rows: set[int],
    budget: int,
) -> set[int]:
    """Select rows covering row-level missingness patterns.

    Within the row-pattern budget:
    - 30% goes to representatives of the most frequent distinct patterns
    - 30% goes to representatives of the least frequent remaining patterns
    - 40% goes to additional rows from the frequency-sorted pattern list,
      skipping already-selected row indices

    If there are not enough distinct patterns or rows to fill these buckets,
    the shortfall is allowed and can be filled later by other sample layers.
    """
    if budget <= 0:
        return set()

    available_rows = {
        row_idx: sig
        for row_idx, sig in row_signatures.items()
        if row_idx not in excluded_rows
    }
    if not available_rows:
        return set()

    pattern_to_rows: dict[frozenset[str], list[int]] = {}
    for row_idx, signature in available_rows.items():
        pattern_to_rows.setdefault(signature, []).append(row_idx)

    for row_list in pattern_to_rows.values():
        row_list.sort()

    patterns_by_frequency = sorted(
        pattern_to_rows.items(),
        key=lambda pair: len(pair[1]),
        reverse=True,
    )

    common_budget = math.floor(budget * 0.30)
    rare_budget = math.floor(budget * 0.30)
    diverse_budget = budget - common_budget - rare_budget

    selected_rows: set[int] = set()
    selected_patterns: set[frozenset[str]] = set()

    # 1) Most frequent distinct patterns: one representative row per pattern
    common_rows_added = 0
    for pattern, row_list in patterns_by_frequency:
        if common_rows_added >= common_budget:
            break
        selected_rows.add(row_list[0])
        selected_patterns.add(pattern)
        common_rows_added += 1

    # 2) Least frequent remaining distinct patterns: one representative
    # row per pattern
    rare_rows_added = 0
    for pattern, row_list in reversed(patterns_by_frequency):
        if rare_rows_added >= rare_budget:
            break
        if pattern in selected_patterns:
            continue
        selected_rows.add(row_list[0])
        selected_patterns.add(pattern)
        rare_rows_added += 1

    # 3) Fill remaining 40% with additional rows from descending frequency
    # order, skipping already-selected row indices
    diverse_rows_added = 0
    for _, row_list in patterns_by_frequency:
        if diverse_rows_added >= diverse_budget:
            break
        for row_idx in row_list:
            if diverse_rows_added >= diverse_budget:
                break
            if row_idx in selected_rows:
                continue
            selected_rows.add(row_idx)
            diverse_rows_added += 1

    return selected_rows


def _select_range_pattern_rows(
    row_signatures: dict[int, frozenset[str]],
    report: ValidatedMissingValueReport,
    excluded_rows: set[int],
    budget: int,
    n_rows: int,
) -> set[int]:
    """Select rows from contiguous runs of identical missingness.

    Two kinds of range patterns are considered with a 50/50 budget split:

    - Missingness type runs: contiguous rows sharing the same (column,
      null_kind) pair, derived directly from RLE spans in the report.
      Each span is already a contiguous run of a single missingness type.

    - Row signature runs: contiguous rows sharing the same frozenset of
      missing columns, derived by a single O(n_rows) scan of row_signatures.

    For each category, one representative (midpoint) is picked per run
    first to ensure coverage across all runs, then remaining budget fills
    from leftover rows.

    Returns:
        Positional row indices representing the range-pattern portion of the
        sample.
    """
    if budget <= 0:
        return set()

    type_run_budget = budget // 2
    signature_run_budget = budget - type_run_budget

    selected_rows: set[int] = set()

    # for each (col, null_kind) pair, keep only the single longest span —
    # this is the most prominent contiguous run of that missingness type
    type_run_best: dict[tuple[str, str], tuple[int, int]] = {}

    for col_name, typed_col_report in report.typed_null_report.columns.items():
        for null_kind, spans in typed_col_report.rle_by_type.items():
            key = (col_name, null_kind)
            for start_row, end_row in spans:
                span_length = end_row - start_row + 1
                # replace stored span if this one is longer
                # (or no span stored yet)
                best = type_run_best.get(key)
                best_length = (best[1] - best[0] + 1) if best else 0
                if span_length > best_length:
                    type_run_best[key] = (start_row, end_row)

    # same for marker nulls — key is (col, marker_string)
    # e.g. ('city', 'unknown')
    marker_cols = report.marker_null_report.columns
    for col_name, marker_col_report in marker_cols.items():
        for marker_string, spans in marker_col_report.rle_by_marker.items():
            key = (col_name, marker_string)
            for start_row, end_row in spans:
                span_length = end_row - start_row + 1
                # replace stored span if this one is longer
                # (or no span stored yet)
                best = type_run_best.get(key)
                best_length = (best[1] - best[0] + 1) if best else 0
                if span_length > best_length:
                    type_run_best[key] = (start_row, end_row)

    sorted_type_spans = sorted(
        type_run_best.values(),
        key=lambda span: span[1] - span[0] + 1,
        reverse=True,
    )
    type_run_representatives: list[int] = []
    type_run_leftovers: list[int] = []

    for start_row, end_row in sorted_type_spans:
        available_span_rows = [
            row_idx
            for row_idx in range(start_row, end_row + 1)
            if row_idx not in excluded_rows
        ]
        if not available_span_rows:
            continue
        midpoint_idx = len(available_span_rows) // 2
        representative = available_span_rows[midpoint_idx]
        type_run_representatives.append(representative)
        for row_idx in available_span_rows:
            if row_idx != representative:
                type_run_leftovers.append(row_idx)

    type_reps_added = set(
        _spread_pick(type_run_representatives, type_run_budget)
    )
    selected_rows.update(type_reps_added)
    remaining_type_budget = type_run_budget - len(type_reps_added)
    if remaining_type_budget > 0:
        selected_rows.update(
            _spread_pick(type_run_leftovers, remaining_type_budget)
        )

    # single O(n_rows) pass to find the longest contiguous run per row signature
    signature_run_best: dict[frozenset[str], tuple[int, int]] = {}
    run_start_idx = 0
    current_signature: frozenset[str] | None = None

    for row_idx in range(n_rows):
        row_sig = row_signatures.get(row_idx, frozenset())
        if row_sig != current_signature:
            if current_signature is not None and current_signature:
                run_end_idx = row_idx - 1
                run_length = run_end_idx - run_start_idx + 1
                best = signature_run_best.get(current_signature)
                best_length = (best[1] - best[0] + 1) if best else 0
                if run_length > best_length:
                    signature_run_best[current_signature] = (
                        run_start_idx,
                        run_end_idx,
                    )
            run_start_idx = row_idx
            current_signature = row_sig

    # commit the final run
    if current_signature is not None and current_signature:
        run_end_idx = n_rows - 1
        run_length = run_end_idx - run_start_idx + 1
        best = signature_run_best.get(current_signature)
        best_length = (best[1] - best[0] + 1) if best else 0
        if run_length > best_length:
            signature_run_best[current_signature] = (run_start_idx, run_end_idx)

    sorted_signature_spans = sorted(
        signature_run_best.values(),
        key=lambda span: span[1] - span[0] + 1,
        reverse=True,
    )
    signature_run_representatives: list[int] = []
    signature_run_leftovers: list[int] = []

    for start_row, end_row in sorted_signature_spans:
        available_span_rows = [
            row_idx
            for row_idx in range(start_row, end_row + 1)
            if row_idx not in excluded_rows
        ]
        if not available_span_rows:
            continue
        midpoint_idx = len(available_span_rows) // 2
        representative = available_span_rows[midpoint_idx]
        signature_run_representatives.append(representative)
        for row_idx in available_span_rows:
            if row_idx != representative:
                signature_run_leftovers.append(row_idx)

    sig_reps_added = set(
        _spread_pick(signature_run_representatives, signature_run_budget)
    )
    selected_rows.update(sig_reps_added)
    remaining_signature_budget = signature_run_budget - len(sig_reps_added)
    if remaining_signature_budget > 0:
        selected_rows.update(
            _spread_pick(signature_run_leftovers, remaining_signature_budget)
        )

    return selected_rows


def _select_edge_case_rows(
    row_signatures: dict[int, frozenset[str]],
    missingness_counts: dict[int, int],
    excluded_rows: set[int],
    budget: int,
    df: pl.DataFrame,
    profile: DatasetProfile,
) -> set[int]:
    """Select outlier and edge-case rows for the sample.

    Budget is split into three sub-categories:

    - Almost-empty rows: rows with the highest number of missing cells,
      exposing heavily-incomplete records to the LLM.

    - Rare missingness combinations: rows whose exact set of missing columns
      appears least often in the dataset, representing unusual patterns.

    - Rare categorical values: rows containing values that appear in the
      bottom 25% by frequency across categorical columns, exposing
      infrequent categories that may need special imputation treatment.

    Returns:
        Positional row indices for the edge-case portion of the sample.
    """
    if budget <= 0:
        return set()

    available_row_set = set(range(df.height)) - excluded_rows
    selected_rows: set[int] = set()

    almost_empty_budget = max(
        1, math.floor(budget * EDGE_CASE_SAMPLE_SPLIT['almost_empty_rows'])
    )
    rare_combo_budget = max(
        1,
        math.floor(
            budget * EDGE_CASE_SAMPLE_SPLIT['rare_missingness_combination_rows']
        ),
    )
    rare_cat_budget = budget - almost_empty_budget - rare_combo_budget

    # sort by descending missing cell count; rows with the most missing
    # cells first
    available_by_missing = sorted(
        available_row_set,
        key=lambda row_idx: missingness_counts.get(row_idx, 0),
        reverse=True,
    )
    selected_rows.update(
        _spread_pick(available_by_missing, almost_empty_budget)
    )

    # count how often each distinct signature appears across all rows in
    # the dataset, then sort available rows so those with the rarest
    # signature come first
    signature_frequency: Counter[frozenset[str]] = Counter(
        row_signatures.values()
    )
    available_not_almost_empty = available_row_set - selected_rows
    available_by_rarity = sorted(
        available_not_almost_empty,
        key=lambda row_idx: signature_frequency.get(
            row_signatures.get(row_idx, frozenset()), 0
        ),
    )
    selected_rows.update(_spread_pick(available_by_rarity, rare_combo_budget))

    available_for_cats = available_row_set - selected_rows
    if available_for_cats and rare_cat_budget > 0:
        selected_rows.update(
            _find_rare_categorical_rows(
                available_for_cats, rare_cat_budget, df, profile, selected_rows
            )
        )

    return selected_rows


def _find_rare_categorical_rows(
    available_rows: set[int],
    budget: int,
    df: pl.DataFrame,
    profile: DatasetProfile,
    already_selected: set[int],
) -> set[int]:
    """Select rows with rare categorical values.

    Builds per-column candidate lists of rows whose value falls at or below
    the 25th-percentile frequency, then round-robins across columns until
    the budget is filled, ensuring equal representation across all columns.

    Returns:
        Positional row indices for rare-categorical-value rows.
    """
    df_indexed = df.with_row_index('_row_idx')
    col_rare_row_candidates: dict[str, list[int]] = {}

    for col_name, col_meta in profile.columns.items():
        if col_meta.get('kind') != 'categorical' or col_name not in df.columns:
            continue

        # count value frequency across available rows (non-null only)
        value_counts_df = (
            df_indexed.filter(pl.col('_row_idx').is_in(list(available_rows)))
            .select([col_name, '_row_idx'])
            .filter(pl.col(col_name).is_not_null())
            .group_by(col_name)
            .agg(pl.len().alias('freq'))
        )
        if value_counts_df.height == 0:
            continue

        # values at or below the 25th percentile frequency are considered rare
        cutoff_quantile = value_counts_df['freq'].quantile(
            0.25, interpolation='nearest'
        )
        if cutoff_quantile is None:
            continue

        rare_values = (
            value_counts_df.filter(pl.col('freq') <= cutoff_quantile)
            .get_column(col_name)
            .to_list()
        )
        if not rare_values:
            continue

        col_rare_rows = (
            df_indexed.filter(
                pl.col('_row_idx').is_in(list(available_rows))
                & pl.col(col_name).is_in(rare_values)
            )
            .get_column('_row_idx')
            .to_list()
        )
        if col_rare_rows:
            col_rare_row_candidates[col_name] = col_rare_rows

    # round-robin across columns to ensure equal representation
    selected_rows: set[int] = set()
    col_names = list(col_rare_row_candidates.keys())
    col_pointers = {col: 0 for col in col_names}
    rows_added = 0

    while rows_added < budget:
        made_progress = False
        for col_name in col_names:
            if rows_added >= budget:
                break
            candidates = col_rare_row_candidates[col_name]
            pointer = col_pointers[col_name]
            # advance past rows already picked in any bucket
            while pointer < len(candidates) and (
                candidates[pointer] in selected_rows
                or candidates[pointer] in already_selected
            ):
                pointer += 1
            col_pointers[col_name] = pointer
            if pointer < len(candidates):
                selected_rows.add(candidates[pointer])
                col_pointers[col_name] = pointer + 1
                rows_added += 1
                made_progress = True
        if not made_progress:
            break  # all columns exhausted

    return selected_rows


def _select_clean_rows(
    missingness_counts: dict[int, int],
    excluded_rows: set[int],
    budget: int,
    n_rows: int,
) -> set[int]:
    """Fill remaining budget with clean or near-clean rows.

    Provides baseline reference rows without any missing values so the LLM
    can compare imputed values against the distribution of complete records.
    Prefers rows with zero missing cells; falls back to least-missing rows
    if not enough clean rows exist. Spreads selection for spatial diversity
    across the dataset.

    Returns:
        Positional row indices for the clean-comparison portion of the
        sample.
    """
    if budget <= 0:
        return set()

    available_row_set = set(range(n_rows)) - excluded_rows
    if not available_row_set:
        return set()

    # prefer fully clean rows; spread-pick for spatial diversity
    clean_rows = sorted(
        row_idx
        for row_idx in available_row_set
        if missingness_counts.get(row_idx, 0) == 0
    )
    if len(clean_rows) >= budget:
        return set(_spread_pick(clean_rows, budget))

    # not enough clean rows — fill remainder with least-missing available rows
    selected_rows: set[int] = set(clean_rows)
    remaining_budget = budget - len(selected_rows)

    near_clean_rows = sorted(
        available_row_set - selected_rows,
        key=lambda row_idx: missingness_counts.get(row_idx, 0),
    )
    selected_rows.update(_spread_pick(near_clean_rows, remaining_budget))

    return selected_rows


def create_representative_sample(
    df: pl.DataFrame,
    report: ValidatedMissingValueReport,
    profile: DatasetProfile,
    is_wide: bool,
    text_heavy: bool,
) -> pl.DataFrame:
    """Create a sample DataFrame representative of the missingness patterns
    in the target dataset.

    Builds the sample in five prioritised layers:

    1. Missingness type rows — covers every distinct (column, null_kind) pair.
    2. Row pattern rows — covers distinct sets of missing columns per row.
    3. Range pattern rows — covers contiguous runs of identical missingness.
    4. Edge case rows — almost-empty, rare combinations, rare categories.
    5. Clean comparison rows — zero-missing rows as baseline reference.

    Returns:
        Sampled DataFrame. Returns df unchanged if the dataset is smaller
        than the target sample size for its classification tier.
    """
    n_rows = df.height
    if n_rows == 0:
        return df

    target_size = _compute_target_sample_size(n_rows, is_wide, text_heavy)
    if n_rows <= target_size:
        return df

    row_signatures, missingness_counts = _build_row_signatures(report)

    selected_rows = _select_missingness_type_rows(report)
    type_row_count = len(selected_rows)

    if type_row_count >= target_size:
        log.warning(
            f'Missingness type rows ({type_row_count}) exceed target '
            f'sample size ({target_size}); returning type rows only.'
        )
        return df[sorted(selected_rows)[:target_size]]

    remaining_budget = target_size - len(selected_rows)

    row_pattern_budget = max(
        1,
        math.floor(
            remaining_budget * SAMPLE_COMPOSITION_PCTS['row_pattern_rows']
        ),
    )
    row_pattern_rows = _select_row_pattern_rows(
        row_signatures, excluded_rows=selected_rows, budget=row_pattern_budget
    )
    selected_rows.update(row_pattern_rows)
    remaining_budget = target_size - len(selected_rows)

    range_pattern_budget = max(
        1,
        math.floor(
            remaining_budget * SAMPLE_COMPOSITION_PCTS['range_pattern_rows']
        ),
    )
    range_pattern_rows = _select_range_pattern_rows(
        row_signatures,
        report=report,
        excluded_rows=selected_rows,
        budget=range_pattern_budget,
        n_rows=n_rows,
    )
    selected_rows.update(range_pattern_rows)
    remaining_budget = target_size - len(selected_rows)

    edge_case_budget = max(
        1,
        math.floor(
            remaining_budget * SAMPLE_COMPOSITION_PCTS['edge_case_rows']
        ),
    )
    edge_case_rows = _select_edge_case_rows(
        row_signatures,
        missingness_counts=missingness_counts,
        excluded_rows=selected_rows,
        budget=edge_case_budget,
        df=df,
        profile=profile,
    )
    selected_rows.update(edge_case_rows)

    clean_budget = target_size - len(selected_rows)
    clean_rows = _select_clean_rows(
        missingness_counts,
        excluded_rows=selected_rows,
        budget=clean_budget,
        n_rows=n_rows,
    )
    selected_rows.update(clean_rows)

    final_indices = sorted(selected_rows)

    log.info(
        f'[sampler] representative sample: '
        f'target={target_size} actual={len(final_indices)} '
        f'(type={type_row_count} '
        f'row_pattern={len(row_pattern_rows)} '
        f'range_pattern={len(range_pattern_rows)} '
        f'edge_case={len(edge_case_rows)} '
        f'clean={len(clean_rows)})'
    )

    return df[final_indices]


# ---------------------------------------------------------------------------
# JSON sample — a small, prompt-ready subset of the Parquet sample
# ---------------------------------------------------------------------------


def _select_json_missing_rows(
    report: AlignedNullReport,
    row_signatures: dict[int, frozenset[str]],
    budget: int,
) -> set[int]:
    """Selects representative missing-value rows up to the row budget.

    Priority order:
    - 1 row per column — midpoint of the longest contiguous null block,
      to avoid start-of-dataset bias.
    - Remaining budget split 50/50 for:
      - 1 row per distinct set of missing columns (row-level pattern).
      - 3 evenly-spaced rows from the longest contiguous null block per
        column, to expose concentrated runs.

    Args:
        report: workflow null report for the aligned DataFrame.
        row_signatures: maps row index → set of column names missing in
            that row.
        budget: maximum number of rows to return.

    Returns:
        Positional row indices, at most budget entries.
    """
    if budget <= 0:
        return set()

    selected: set[int] = set()

    # Priority 1: 1 row per column — midpoint of longest span.
    # Avoids start-of-dataset bias.
    for col in report.columns:
        if len(selected) >= budget:
            break
        start_row, end_row = max(col.spans, key=lambda s: s[1] - s[0])
        selected.add((start_row + end_row) // 2)

    remaining = budget - len(selected)
    if remaining <= 0:
        return selected

    # Priority 2a: 1 row per distinct set of missing columns.
    # Most frequent patterns first to cover common cases within budget.
    col_pattern_budget = remaining // 2
    pattern_to_rows: dict[frozenset[str], list[int]] = {}
    for row_idx, sig in row_signatures.items():
        if row_idx not in selected:
            pattern_to_rows.setdefault(sig, []).append(row_idx)

    col_pattern_rows: set[int] = set()
    for row_list in sorted(pattern_to_rows.values(), key=len, reverse=True):
        if len(col_pattern_rows) >= col_pattern_budget:
            break
        col_pattern_rows.add(sorted(row_list)[0])
    selected.update(col_pattern_rows)

    remaining = budget - len(selected)
    if remaining <= 0:
        return selected

    # Priority 2b: 3 evenly-spaced rows from the longest contiguous block per
    # column. Three rows makes the run visible to the LLM — a single row would
    # look like a scattered occurrence.
    span_rows: set[int] = set()
    for col in report.columns:
        if len(span_rows) + len(selected) >= budget:
            break
        start_row, end_row = max(col.spans, key=lambda s: s[1] - s[0])
        candidates = [
            r
            for r in range(start_row, end_row + 1)
            if r not in selected and r not in span_rows
        ]
        for r in _spread_pick(candidates, 3):
            if len(span_rows) + len(selected) >= budget:
                break
            span_rows.add(r)

    selected.update(span_rows)
    return selected


def _serialize_json_sample(df: pl.DataFrame, indices: list[int]) -> dict:
    """Builds the JSON sample structure from selected row indices.

    String values longer than JSON_SAMPLE_STRING_TRUNCATE_LENGTH are truncated
    with a trailing '...'. Non-JSON-native types are cast to str.

    Args:
        df: sampled DataFrame with a solantis_id column.
        indices: sorted positional row indices to include.

    Returns:
        Dict with 'columns' (excluding solantis_id) and 'rows' (list of
        {solantis_id, values} objects).
    """
    trunc = JSON_SAMPLE_STRING_TRUNCATE_LENGTH
    columns = [c for c in df.columns if c != 'solantis_id']
    rows = []
    for row in df[indices].iter_rows(named=True):
        values: dict = {}
        for col in columns:
            val = row[col]
            # convert NaN and Inf to None so it can be serialized to JSON null
            if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                val = None
            elif isinstance(val, str) and len(val) > trunc:
                val = val[:trunc] + '...'
            values[col] = val
        rows.append({'solantis_id': row['solantis_id'], 'values': values})
    return {'columns': columns, 'rows': rows}


def _truncate_to_token_limit(sample: dict) -> str:
    """Serializes a sample dict to JSON, removing trailing rows until it fits
    within JSON_SAMPLE_MAX_TOKENS.

    Args:
        sample: dict with 'columns' and 'rows' keys.

    Returns:
        JSON string at or below the token limit.
    """
    enc = tiktoken.get_encoding('cl100k_base')

    def _count(s: str) -> int:
        return len(enc.encode(s))

    serialized = json.dumps(sample, default=str)
    if _count(serialized) <= JSON_SAMPLE_MAX_TOKENS:
        return serialized

    rows = sample['rows']
    while rows and _count(serialized) > JSON_SAMPLE_MAX_TOKENS:
        rows.pop()
        serialized = json.dumps(sample, default=str)
    return serialized


def create_json_sample(
    df: pl.DataFrame,
    report: AlignedNullReport,
    profile: DatasetProfile,
    category: DatasetSizeCategory,
) -> str:
    """Creates a compact JSON sample from the Parquet sample for prompt
    injection.

    Composes rows with a 50/30/20 split:
    - ~50% rows with missing values, prioritising type and pattern coverage.
    - ~30% fully clean rows (no missing values).
    - ~20% diversity rows: almost-empty, rare missingness combos, rare
      categorical values.
    Backfills remaining slots from unselected missing rows, then clean rows,
    then any row. Truncates to the token limit by dropping trailing rows.

    Args:
        df: sampled DataFrame; must contain a solantis_id column.
        report: validated missing value report for df.
        profile: dataset profile used for categorical column detection.
        category: dataset size category controlling the target row count.

    Returns:
        JSON string with keys 'columns' and 'rows', within the token limit.
    """
    if 'solantis_id' not in df.columns:
        raise ValueError('df must contain solantis_id column')

    n_rows = df.height
    target_size = min(JSON_SAMPLE_ROWS[category], n_rows)
    if target_size == 0:
        return json.dumps({'columns': list(df.columns), 'rows': []})

    row_signatures, missingness_counts = _build_row_signatures(report)

    missing_budget = math.floor(target_size * 0.50)
    clean_budget = math.floor(target_size * 0.30)
    diversity_budget = target_size - missing_budget - clean_budget

    missing_rows = _select_json_missing_rows(
        report, row_signatures, missing_budget
    )
    clean_rows = _select_clean_rows(
        missingness_counts,
        excluded_rows=missing_rows,
        budget=clean_budget,
        n_rows=n_rows,
    )
    diversity_rows = _select_edge_case_rows(
        row_signatures,
        missingness_counts=missingness_counts,
        excluded_rows=missing_rows | clean_rows,
        budget=diversity_budget,
        df=df,
        profile=profile,
    )

    selected = missing_rows | clean_rows | diversity_rows
    remaining = target_size - len(selected)

    # backfill: unselected missing rows first, then clean, then any row
    if remaining > 0:
        all_missing = set(row_signatures.keys()) - selected
        all_clean = {
            r
            for r in range(n_rows)
            if missingness_counts.get(r, 0) == 0 and r not in selected
        }
        backfill_pool = (
            list(all_missing)
            + list(all_clean - all_missing)
            + [
                r
                for r in range(n_rows)
                if r not in selected
                and r not in all_missing
                and r not in all_clean
            ]
        )
        selected.update(backfill_pool[:remaining])

    sample = _serialize_json_sample(df, sorted(selected))
    return _truncate_to_token_limit(sample)
