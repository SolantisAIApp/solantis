import logging
import math
from collections import Counter
from typing import Union

import polars as pl

from solantis_mvp.worker.schemas.state import (
    DatasetProfile,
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
    report: ValidatedMissingValueReport,
) -> tuple[dict[int, frozenset[str]], dict[int, int]]:
    """Build per-row missingness profiles from RLE spans.

    Expands all RLE spans in the report into a mapping from positional row
    index to the set of column names that are missing in that row. Also
    produces a count of missing cells per row for edge-case detection.

    Returns:
        A tuple (row_signatures, missingness_counts) where:
        - row_signatures: maps positional row index → frozenset of column
          names that are missing in that row. Rows with no missing values
          are absent from this dict.
        - missingness_counts: maps positional row index → total number of
          missing cells in that row (across all null kinds and markers).
          Rows with no missing values are absent from this dict.
    """
    staging: dict[int, set[str]] = {}

    def _add_spans(col_name: str, spans: list[tuple[int, int]]) -> None:
        for start_row, end_row in spans:
            for row_idx in range(start_row, end_row + 1):
                if row_idx not in staging:
                    staging[row_idx] = set()
                staging[row_idx].add(col_name)

    for col_name, typed_col_report in report.typed_null_report.columns.items():
        for spans in typed_col_report.rle_by_type.values():
            _add_spans(col_name, spans)

    marker_cols = report.marker_null_report.columns
    for col_name, marker_col_report in marker_cols.items():
        for spans in marker_col_report.rle_by_marker.values():
            _add_spans(col_name, spans)

    row_signatures = {
        row_idx: frozenset(cols) for row_idx, cols in staging.items()
    }
    missingness_counts = {
        row_idx: len(cols) for row_idx, cols in staging.items()
    }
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
        df_indexed = df.with_row_index('_row_idx')

        # build per-column candidate lists: rows containing
        # bottom-25%-frequency values
        col_rare_row_candidates: dict[str, list[int]] = {}

        for col_name, col_meta in profile.columns.items():
            if (
                col_meta.get('kind') != 'categorical'
                or col_name not in df.columns
            ):
                continue

            # count how often each value appears in this column across
            # available rows, restricted to non-null values so missing
            # cells don't skew the frequency
            value_counts_df = (
                df_indexed.filter(
                    pl.col('_row_idx').is_in(list(available_for_cats))
                )
                .select([col_name, '_row_idx'])
                .filter(pl.col(col_name).is_not_null())
                .group_by(col_name)
                .agg(pl.len().alias('freq'))
            )
            if value_counts_df.height == 0:
                continue

            # values at or below the 25th percentile frequency are
            # considered rare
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
                    pl.col('_row_idx').is_in(list(available_for_cats))
                    & pl.col(col_name).is_in(rare_values)
                )
                .get_column('_row_idx')
                .to_list()
            )
            if col_rare_rows:
                col_rare_row_candidates[col_name] = col_rare_rows

        # round-robin across columns: each round picks one row per column until
        # budget is filled, ensuring equal representation across all columns
        col_names = list(col_rare_row_candidates.keys())
        col_pointers = {col: 0 for col in col_names}
        rare_cat_rows_added = 0

        while rare_cat_rows_added < rare_cat_budget:
            made_progress = False
            for col_name in col_names:
                if rare_cat_rows_added >= rare_cat_budget:
                    break
                candidates = col_rare_row_candidates[col_name]
                pointer = col_pointers[col_name]
                # advance past rows already selected in a previous round
                while (
                    pointer < len(candidates)
                    and candidates[pointer] in selected_rows
                ):
                    pointer += 1
                col_pointers[col_name] = pointer
                if pointer < len(candidates):
                    selected_rows.add(candidates[pointer])
                    col_pointers[col_name] = pointer + 1
                    rare_cat_rows_added += 1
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
