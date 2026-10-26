"""Checks the planner runs on a step before it plans the step."""

import json
import math
import string
from typing import Annotated, Any, Literal, Optional

import polars as pl
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.source_profiling import scan_source_file
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.tools.exploration_tools import (
    _pick_random_rows,
    _resolve_source,
)
from solantis_operators.shared.fill import _cast_to_column
from solantis_operators.web_lookup.extract import (
    KEY_VALUES_EXTRACTED_PER_CALL,
    extract,
)
from solantis_operators.web_lookup.fetch import (
    SourceType,
    _check_request_template,
    fetch,
)

# share of a column's known values a step must reproduce for the column to
# pass, since below it the step's values differ from the target's
KNOWN_VALUES_AGREEMENT_SHARE = 0.95
# fewest known values compared for a column to count as verified, since
# fewer cannot tell agreement from chance and the column passes unverified
MIN_KNOWN_VALUES_COMPARED = 3
# confidence of a passing step that could not compare known values, and the
# least a verified one gets, because its keys match and each cell has one value
UNVERIFIED_STEP_CONFIDENCE = 0.6
# an unverified join that fills less than this share of a column's missing
# values may match keys by coincidence, so it gets the lowest confidence
RARE_MATCH_FILLED_SHARE = 0.1
RARE_MATCH_CONFIDENCE = 0.4
# z for 95 percent certainty, so a verified step's confidence is the agreement
# rate its comparisons prove with that certainty (Wilson score lower bound)
WILSON_Z = 1.96
# the most decimals a step's value is compared at with a known value
MAX_COMPARE_DECIMALS = 6
# rows shown in example_filled_rows and in example_known_rows, each
CHECK_EXAMPLE_ROW_COUNT = 5
# the most disagreeing rows among the known examples, so the rest always
# shows agreeing rows when there are any, also for a step that passes
MAX_DISAGREEING_EXAMPLE_ROWS = 3
# why a missing cell stays empty after the join, in the order they are
# checked, and a cell gets the first that applies so the counts never overlap
JOIN_NOT_FILLED_CAUSES = (
    'target key empty',
    'target key not in source',
    'matched source cell empty',
    'matched source rows disagree',
)
# why a missing cell stays empty after the lookup, checked in the same way
LOOKUP_NOT_FILLED_CAUSES = (
    'target key empty',
    'no other row with the same key has a value',
    'other rows with the same key disagree',
)
# why a missing cell stays empty after the target compute step, checked in
# the same way
COMPUTE_NOT_FILLED_CAUSES = (
    'formula input empty',
    'formula gives no value',
)
# missing keys and known keys tested on a source with one request per key,
# so a check costs about $0.19 and still tells a good source from a poor one
WEB_SAMPLE_KEY_COUNT = 8
# missing keys and known keys read from a fixed page, one extract call each;
# up to this many missing keys the counts are exact
FIXED_PAGE_KEY_COUNT = KEY_VALUES_EXTRACTED_PER_CALL
# a column passes only when at least this share of its tested missing keys
# got a value, for a source with one request per key; finding fewer means
# paying a request per key for little fill, usually from the wrong source
PER_KEY_SOURCE_MIN_FOUND_SHARE = 0.5
# the most in dollars one web lookup step should usually cost; above it the
# action asks the planner to try a cheaper way first
WEB_STEP_COST_NUDGE_USD = 1.0
# what one search request costs in dollars, one search provider credit;
# a page or API download costs nothing
SEARCH_COST_PER_REQUEST_USD = 0.008
# what the extract LLM costs in dollars to read one request's pages,
# measured on searches
EXTRACT_COST_PER_REQUEST_USD = 0.004
# when a step sends more than this many requests, the action asks the
# planner to try a cheaper way first, as it does above the cost
REQUEST_NUDGE_COUNT = 20
# why a missing cell stays empty after the web lookup, checked in the same
# way; the first two need no request, the last two come from the requests
WEB_NOT_FILLED_CAUSES = (
    'row excluded by step filter',
    'target key empty',
    'no web page returned',
    'value not found in web source',
)


def _build_match_check(
    known_lf: pl.LazyFrame, column: str, formula_expr: pl.Expr
) -> pl.Expr:
    """Build an expression that checks, for each row, that a formula
    gives the column's actual value.

    Numbers match when they agree at the most common number of decimals
    of the column's known values, e.g. 6.333 matches 6.33 when most
    values have 2 decimals. Anything else must be exactly equal.

    Args:
        known_lf: The rows whose column value and formula inputs are
            known.
        column: The column the formula computes, e.g. "market_value".
        formula_expr: The formula, e.g. pl.sql_expr("price * quantity").

    Returns:
        An expression giving one True or False per row: True where the
        formula's value matches the column's value, False where it does
        not or either is null.
    """
    actual_expr = pl.col(column)
    column_dtype = known_lf.collect_schema()[column]
    # the type of the formula's result, e.g. Float64 for price * quantity,
    # read from the query plan without computing any value
    formula_dtype = known_lf.select(formula_expr).collect_schema().dtypes()[0]

    if not (column_dtype.is_numeric() and formula_dtype.is_numeric()):
        # not numbers, e.g. text: compare both as text, so "Ann Lee"
        # matches only "Ann Lee". A comparison with null gives null,
        # which fill_null turns into False, a mismatch
        return (
            formula_expr.cast(pl.String) == actual_expr.cast(pl.String)
        ).fill_null(False)

    # count the decimals each known value is written with: write the
    # number as text ("1234.56"), split it at the decimal point
    # (["1234", "56"]), take the part after it ("56", or null for a
    # number without one, e.g. "12") and count its characters (2). A
    # null count means no decimals, so it becomes 0
    decimals_expr = (
        actual_expr.cast(pl.String)
        .str.split('.')
        .list.get(1, null_on_oob=True)
        .str.len_chars()
        .fill_null(0)
    )
    # the most common decimal count over all known values, e.g. 2 when
    # most are amounts like 1234.56. mode() returns every most common
    # count on a tie, first() keeps one, and item() reads the single
    # value; an empty known_lf gives None, read as 0
    common_decimals = (
        known_lf.select(decimals_expr.mode().first()).collect().item() or 0
    )
    # a value matches when it is at most half a unit of the last decimal
    # away, i.e. when it rounds to the actual value: 0.005 for 2
    # decimals, so 6.333 matches 6.33 but 6.0 does not match 6.01. The
    # tiny margin absorbs float error, e.g. 6.335 stored as 6.33499999
    tolerance = 0.5 * 10 ** -min(common_decimals, MAX_COMPARE_DECIMALS)
    # a null on either side gives null, which fill_null turns into False
    is_close = (formula_expr - actual_expr).abs() <= tolerance + 1e-9
    return is_close.fill_null(False)


def _validate_check_source_join_step_args(
    target_lf: pl.LazyFrame,
    source_lf: pl.LazyFrame,
    target_columns: list[str],
    source_handle: str,
    target_key_columns: list[str],
    source_key_columns: list[str],
    source_columns: list[str],
) -> Optional[str]:
    """Validate the arguments of a check_source_join_step call against the
    data.

    Args:
        target_lf: The target dataset.
        source_lf: The source the step reads.
        target_columns: The target columns the step fills.
        source_handle: The source's handle, e.g. "company_directory".
        target_key_columns: The target columns that find a row's match.
        source_key_columns: The source columns they match, in order.
        source_columns: The source column that fills each target column.

    Returns:
        One sentence naming the problem, e.g. "Unknown target column
        'region'. The target has the columns [...].", or None when the
        arguments fit the data.
    """
    if not target_columns or not target_key_columns:
        return 'target_columns and target_key_columns need at least one column.'
    # the source column that fills a target column and the source key that
    # matches a target key are found by position
    if len(target_columns) != len(source_columns):
        return (
            'target_columns and source_columns must have the same length: '
            'source_columns names the source column that fills each target '
            'column, in the same order.'
        )
    if len(target_key_columns) != len(source_key_columns):
        return (
            'target_key_columns and source_key_columns must have the same '
            'length: source_key_columns names the source column that '
            'matches each target key column, in the same order.'
        )
    target_names = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    for name in [*target_columns, *target_key_columns]:
        if name not in target_names:
            return (
                f'Unknown target column {name!r}. The target has the columns '
                f'{target_names}.'
            )
    source_names = source_lf.collect_schema().names()
    for name in [*source_columns, *source_key_columns]:
        if name not in source_names:
            return (
                f'Unknown column {name!r} in {source_handle!r}. It has the '
                f'columns {source_names}.'
            )
    return None


def _join_target_to_source(
    target_lf: pl.LazyFrame,
    source_lf: pl.LazyFrame,
    target_columns: list[str],
    target_key_columns: list[str],
    source_key_columns: list[str],
    source_columns: list[str],
) -> pl.LazyFrame:
    """Join every target row to the source rows of its key.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per target key and target column, from
            `_mark_parent_fills`.
        source_lf: The source the step reads.
        target_columns: The target columns the step fills.
        target_key_columns: The target columns that find a row's match.
        source_key_columns: The source columns they match, in order.
        source_columns: The source column that fills each target column.

    Returns:
        The target rows with these columns added: "__key_empty" and
        "__key_in_source", and for each target column, e.g. "industry",
        "__source_values_industry", how many different values the
        source rows of the key hold, "__fill_industry", the value that
        fills the cell, and "__known_industry", the target's own value
        in the form it is compared in. For target column "city" joined
        on "office_id", shown as two parts of one frame:

        office_id  city  __key_empty  __key_in_source
        K1         Lyon  false        true
        M1         null  false        true
        D1         null  false        true
        X9         null  false        false
        null       null  true         false

        office_id  __source_values_city  __fill_city  __known_city
        K1         1                     Lyon         Lyon
        M1         1                     Oslo         null
        D1         2                     null         null
        X9         0                     null         null
        null       0                     null         null

        The target's other columns and the join's own columns, e.g.
        "__key_0", stay in the frame too. One more True/False column,
        "__key_filled_by_parent", says the row's key is empty and a parent
        step fills it. And per target column, e.g.
        "__source_conflicting_values_city", the source's different values
        where its rows of the key disagree, e.g. ["Bern", "Genf"].
    """
    # --- Key and value columns ---
    # one shared name per pair of key columns, e.g. "__key_0" for target
    # "company_domain" and source "domain", so both sides join on it
    key_names = [f'__key_{index}' for index in range(len(target_key_columns))]
    # the source column names the step reads, each once and in order, e.g.
    # ["industry", "country"], since two target columns can read the same one
    value_columns = list(dict.fromkeys(source_columns))

    # --- Source values per key ---
    # keys match as text, so an id read as a number in one file and as
    # text in the other still matches
    source_key_exprs = [
        pl.col(column).cast(pl.String).alias(key_name)
        for column, key_name in zip(source_key_columns, key_names)
    ]
    # several source rows of one key fill a cell only when they agree on one
    # value, and empty source cells hold no value so they are skipped
    value_count_exprs = [
        pl.col(column).drop_nulls().n_unique().alias(f'__values_{column}')
        for column in value_columns
    ]
    first_value_exprs = [
        pl.col(column).drop_nulls().first().alias(f'__first_{column}')
        for column in value_columns
    ]
    # the different values themselves, sorted, so the examples can show
    # what disagreeing source rows hold, e.g. ["Energy", "Software"]
    distinct_value_exprs = [
        pl.col(column)
        .drop_nulls()
        .unique()
        .sort()
        .alias(f'__distinct_{column}')
        for column in value_columns
    ]
    source_by_key_lf = (
        # the source's keys under the shared key names, and its value columns
        source_lf.select(source_key_exprs + value_columns)
        # a source row with an empty key part matches no target row
        .drop_nulls(key_names)
        # one group per key, holding all source rows of that key
        .group_by(key_names)
        # one row per key with its source row count, and per value column
        # the number of different values, the first value and the list of
        # different values, e.g. {"__key_0": "lumen.io", "__source_rows": 2,
        #  "__values_industry": 2, "__first_industry": "Retail",
        #  "__distinct_industry": ["Retail", "Travel"]}
        .agg(
            [pl.len().alias('__source_rows')]
            + value_count_exprs
            + first_value_exprs
            + distinct_value_exprs
        )
    )

    # --- Target rows joined to the source values of their key ---
    target_key_exprs = [
        pl.col(column).cast(pl.String).alias(key_name)
        for column, key_name in zip(target_key_columns, key_names)
    ]
    joined_lf = (
        # add the target's key columns under the shared key names
        target_lf.with_columns(target_key_exprs)
        # a left join keeps every target row, and a row whose key is not in
        # the source gets nulls in the source columns. A null key never
        # matches, so a row with an empty key part finds no source row either
        .join(source_by_key_lf, on=key_names, how='left')
        # flag the rows with an empty key part, and the rows whose key the
        # source holds, read from the source row count the join added
        .with_columns(
            pl.any_horizontal(
                [pl.col(key_name).is_null() for key_name in key_names]
            ).alias('__key_empty'),
            pl.col('__source_rows').is_not_null().alias('__key_in_source'),
            # True in every row where at least one key part is filled by a
            # parent step and the rest is there already, so the row has a full
            # key at run time
            (
                # at least one key part is empty in the data now
                pl.any_horizontal(
                    [pl.col(key_name).is_null() for key_name in key_names]
                )
                # and every key part holds a value or a parent fills it, so
                # all rows with a full key once the parents have run
                & pl.all_horizontal(
                    [
                        pl.col(column).is_not_null()
                        | pl.col(f'__parent_filled_{column}')
                        for column in target_key_columns
                    ]
                )
            ).alias('__key_filled_by_parent'),
        )
    )

    # --- Fill and known values per target column ---
    target_schema = target_lf.collect_schema()
    source_schema = source_lf.collect_schema()
    per_column_exprs = []
    for target_column, source_column in zip(target_columns, source_columns):
        source_values = pl.col(f'__values_{source_column}').fill_null(0)
        fill_value = pl.when(source_values == 1).then(
            pl.col(f'__first_{source_column}')
        )
        known_value = pl.col(target_column)
        # a number written as text, e.g. "9.50" in a column that also holds
        # "N/A", is compared as the number it means. Text that is no number
        # is not compared, since the step only fills empty cells
        if (
            target_schema[target_column] == pl.String
            and source_schema[source_column].is_numeric()
        ):
            known_value = known_value.cast(pl.Float64, strict=False)
        if (
            source_schema[source_column] == pl.String
            and target_schema[target_column].is_numeric()
        ):
            fill_value = fill_value.cast(pl.Float64, strict=False)
        # the source's different values where its rows of the key disagree,
        # null where they hold one value or none
        source_conflicting_values = pl.when(source_values > 1).then(
            pl.col(f'__distinct_{source_column}')
        )
        per_column_exprs += [
            source_values.alias(f'__source_values_{target_column}'),
            fill_value.alias(f'__fill_{target_column}'),
            known_value.alias(f'__known_{target_column}'),
            source_conflicting_values.alias(
                f'__source_conflicting_values_{target_column}'
            ),
        ]
    return joined_lf.with_columns(per_column_exprs)


def _count_source_join_results(
    joined_lf: pl.LazyFrame, target_columns: list[str]
) -> tuple[list[dict], dict[str, pl.Expr], dict[str, pl.Expr]]:
    """Count for each target column what the join fills, why the rest
    stays empty, and how its known values agree with the source. A cell a
    parent step fills is not missing.

    Args:
        joined_lf: The target joined to the source, one row per target
            row. Besides the target's columns it holds
            - "__key_empty": True when a part of the row's key is empty.
            - "__key_in_source": True when the source has the row's key.
            - "__key_filled_by_parent": True when a parent fills the empty
              key parts.
            and for each target column, e.g. "industry",
            - "__source_values_industry": how many different values the
              source rows of the key hold, 0 when none.
            - "__fill_industry": the value the join fills in, null unless
              the source rows of the key hold exactly one value.
            - "__known_industry": the target's own value in the form it
              is compared in, null when the cell is missing.
            - "__parent_filled_industry": True where a parent fills the
              cell.
        target_columns: The target columns the step fills.

    Returns:
        One result per target column, e.g. [{"column": "industry",
        "missing": 521, "filled": 472, "cells_not_filled_count": 49,
        "causes": {"target key not in source": 24, "matched source rows
        disagree": 25}, "known_compared": 4341, "known_agreeing": 4341}].
        "causes" is left out when every missing value is filled.
        filled_using_parent_values and estimated are there only when some
        filled cells depend on a key a parent fills, which the join cannot
        see yet, so the count is an upper bound.
        And per target column the expression this function counts the
        cells the step fills with, True in a row where it fills the cell,
        for the check's record, e.g. {"industry": <expression>}.
        And per target column the expression that gives the cause of each
        missing cell the step leaves empty, null in every other row, for
        the still-missing examples, e.g. {"industry": <expression>}.
    """
    # one expression per target column; each gives a struct of that
    # column's counts, e.g. {"missing": 521, "filled": 472, ...}
    column_count_exprs = []
    is_filled_exprs = {}
    cause_exprs = {}
    for column in target_columns:
        # --- Outcome of each missing cell ---
        # expression for the column "__source_values_industry", which holds
        # per row the number of different values the source has for its key
        source_values = pl.col(f'__source_values_{column}')
        # one text label per row, a cause or a fill; the first condition
        # that holds sets it, so each later condition only sees the rows the
        # earlier ones left
        outcome = (
            # the key comes from a parent, an upper bound
            pl.when(pl.col('__key_filled_by_parent'))
            .then(pl.lit('filled using parent values'))
            # excludes keys a parent fills, already labeled above
            .when(pl.col('__key_empty'))
            .then(pl.lit('target key empty'))
            .when(~pl.col('__key_in_source'))
            .then(pl.lit('target key not in source'))
            .when(source_values == 0)
            .then(pl.lit('matched source cell empty'))
            .when(source_values > 1)
            .then(pl.lit('matched source rows disagree'))
            # the source rows of the key hold exactly one value
            .otherwise(pl.lit('filled'))
        )
        # a cell a parent fills is not missing for this step
        missing = pl.col(column).is_null() & ~pl.col(
            f'__parent_filled_{column}'
        )
        # the label is set in known cells too, so only missing cells with a
        # filling label count as filled
        is_filled_exprs[column] = missing & outcome.is_in(
            ['filled', 'filled using parent values']
        )
        # the cause of a missing cell the join leaves empty, null elsewhere
        cause_exprs[column] = pl.when(
            missing & outcome.is_in(JOIN_NOT_FILLED_CAUSES)
        ).then(outcome)
        # per label, the number of missing cells with it, e.g. "filled"
        label_count_exprs = [
            (missing & (outcome == label)).sum().alias(label)
            for label in (
                'filled',
                'filled using parent values',
                *JOIN_NOT_FILLED_CAUSES,
            )
        ]

        # --- Known values compared with the source ---
        # a known value is compared when the target holds it and the source
        # rows of its key hold exactly one value. Numbers agree at the
        # column's usual number of decimals, and text agrees only exactly
        compared = (
            pl.col(f'__known_{column}').is_not_null()
            & pl.col(f'__fill_{column}').is_not_null()
        )
        # expression that is True per row where the target's value equals
        # the value the join gives, with the usual decimals read from the
        # compared rows
        agrees = _build_match_check(
            joined_lf.filter(compared),
            f'__known_{column}',
            pl.col(f'__fill_{column}'),
        )
        column_count_exprs.append(
            pl.struct(
                missing.sum().alias('missing'),
                *label_count_exprs,
                compared.sum().alias('known_compared'),
                (compared & agrees).sum().alias('known_agreeing'),
            ).alias(column)
        )
    # every column's counts in one pass, as one dict per column, e.g.
    # {"industry": {"missing": 521, "filled": 472, ...}, "country": {...}}
    counts = joined_lf.select(column_count_exprs).collect().row(0, named=True)

    # --- One result per column ---
    column_results = []
    for column in target_columns:
        column_counts = counts[column]
        causes = {
            cause: column_counts[cause]
            for cause in JOIN_NOT_FILLED_CAUSES
            if column_counts[cause]
        }
        using_parent_values_count = column_counts['filled using parent values']
        column_result = {
            'column': column,
            'missing': column_counts['missing'],
            'filled': column_counts['filled'] + using_parent_values_count,
        }
        if using_parent_values_count:
            column_result['filled_using_parent_values'] = (
                using_parent_values_count
            )
        column_result['cells_not_filled_count'] = sum(causes.values())
        if causes:
            column_result['causes'] = causes
        column_result['known_compared'] = column_counts['known_compared']
        column_result['known_agreeing'] = column_counts['known_agreeing']
        # cells filled with a key a parent fills make the count an upper
        # bound, which the plan shows as "up to"
        if using_parent_values_count:
            column_result['estimated'] = True
        column_results.append(column_result)
    return column_results, is_filled_exprs, cause_exprs


def compute_check_confidence(
    column_results: list[dict], use_rare_match_rule: bool
) -> float:
    """Compute the expected confidence of a step whose check passed.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them, e.g. [{"column": "industry",
            "missing": 521, "filled": 472, ..., "known_compared": 4341,
            "known_agreeing": 4341}].
        use_rare_match_rule: True for a join, whose keys can match by
            coincidence across two files, False for a lookup within the
            target, where a shared key always means the same thing.

    Returns:
        The confidence of the column with the weakest evidence, rounded
        down to 2 decimals, e.g. 0.77 when one column has 13 of 13 known
        values agreeing.
    """
    confidences = []
    for column_result in column_results:
        known_compared_count = column_result['known_compared']
        known_agreeing_count = column_result['known_agreeing']
        # with too few known values to compare, as in enrichment, how many
        # missing values a join fills is the strongest signal. Under 10
        # percent the matches may be coincidence, and above it likely right
        if known_compared_count < MIN_KNOWN_VALUES_COMPARED:
            filled_share = (
                column_result['filled'] / column_result['missing']
                if column_result['missing']
                else 0
            )
            confidences.append(
                RARE_MATCH_CONFIDENCE
                if use_rare_match_rule
                and filled_share < RARE_MATCH_FILLED_SHARE
                else UNVERIFIED_STEP_CONFIDENCE
            )
            continue
        # with enough known values, the confidence is the lowest agreement
        # rate the comparisons prove with 95 percent certainty (Wilson score
        # lower bound), so 13 of 13 proves 0.77 and 4,341 of 4,341 0.99
        agreement_share = known_agreeing_count / known_compared_count
        z_squared = WILSON_Z**2
        agreement_lower_bound = (
            agreement_share
            + z_squared / (2 * known_compared_count)
            - WILSON_Z
            * math.sqrt(
                agreement_share * (1 - agreement_share) / known_compared_count
                + z_squared / (4 * known_compared_count**2)
            )
        ) / (1 + z_squared / known_compared_count)
        # a verified step never ranks below an unverified one
        confidences.append(
            max(UNVERIFIED_STEP_CONFIDENCE, agreement_lower_bound)
        )
    # the step is as trustworthy as its weakest column, and rounding down
    # keeps the confidence from claiming more than the evidence shows
    return math.floor(min(confidences) * 100 + 1e-9) / 100


def _join_step_ids(step_ids: list[str]) -> str:
    """Name step ids joined with commas and a last "and".

    Args:
        step_ids: The step ids, e.g. ["step_1", "step_2", "step_4"].

    Returns:
        The ids, e.g. "step_1, step_2 and step_4", or "step_1" for one.
    """
    return ' and '.join(
        [', '.join(step_ids[:-1]), step_ids[-1]]
        if len(step_ids) > 1
        else step_ids
    )


def _write_fill_count_text(
    column_result: dict[str, Any], depends_on: list[str]
) -> str:
    """Write the part of a summary line that says how many of a column's
    missing values the step would fill, an upper bound when some depend on
    parent steps.

    Args:
        column_result: The column's counts, with missing, filled and
            filled_using_parent_values when some filled cells depend on a
            parent's fill.
        depends_on: The step's parents, e.g. ["step_1", "step_2"], or []
            without parents.

    Returns:
        The text, e.g. "5 of 8 missing values would be filled", or "up to 5
        of 5 missing values would be filled; 5 depend on values that step_1
        and step_2 fill", or "no missing value left to fill" when parents
        fill every missing value or the column has none.
    """
    if column_result['missing'] == 0:
        return 'no missing value left to fill'
    count_text = (
        f'{column_result["filled"]:,} of {column_result["missing"]:,} '
        'missing values would be filled'
    )
    using_parent_values_count = column_result.get(
        'filled_using_parent_values', 0
    )
    if not using_parent_values_count:
        return count_text
    depend_verb = 'depends' if using_parent_values_count == 1 else 'depend'
    fill_verb = 'fills' if len(depends_on) == 1 else 'fill'
    return (
        f'up to {count_text}; {using_parent_values_count:,} {depend_verb} '
        f'on values that {_join_step_ids(depends_on)} {fill_verb}'
    )


def _write_known_values_text(
    column_result: dict[str, Any], step_name: str
) -> str:
    """Write the sentence of a summary line describing one step column's
    known values.

    Args:
        column_result: The column's counts, with known_compared and
            known_agreeing.
        step_name: What the step is called in the sentence, e.g. "join",
            "lookup" or "formula".

    Returns:
        The sentence, e.g. "Known values: 7 of 7 agree.", or with no known
        value compared "Known values: none could be compared, so this join
        is not verified on any known value.", or with one or two that all
        agree "Known values: 2 of 2 agree, too few to verify the join,
        since fewer than 3 agreeing values can be chance."
    """
    compared_count = column_result['known_compared']
    agreeing_count = column_result['known_agreeing']
    if compared_count == 0:
        return (
            'Known values: none could be compared, so this '
            f'{step_name} is not verified on any known value.'
        )
    # a column whose few known values all agree is named unverified, with
    # why; a disagreeing one fails, and the action says so instead
    if (
        compared_count < MIN_KNOWN_VALUES_COMPARED
        and agreeing_count == compared_count
    ):
        return (
            f'Known values: {agreeing_count:,} of {compared_count:,} agree, '
            f'too few to verify the {step_name}, since fewer than '
            f'{MIN_KNOWN_VALUES_COMPARED} agreeing values can be chance.'
        )
    return f'Known values: {agreeing_count:,} of {compared_count:,} agree.'


def _write_source_join_summary(
    column_results: list[dict],
    source_handle: str,
    target_key_columns: list[str],
    source_key_columns: list[str],
    source_columns: list[str],
    depends_on: list[str],
) -> str:
    """Write what check_source_join_step found, one line per target
    column.

    Args:
        column_results: The counts per target column, as
            _count_source_join_results returns them.
        source_handle: The source's handle, e.g. "company_directory".
        target_key_columns: The target columns that find a row's match.
        source_key_columns: The source columns they match, in order.
        source_columns: The source column that fills each target column.
        depends_on: The step's parents, named where a count depends on
            their fills, e.g. ["step_1"], or [] without parents.

    Returns:
        The summary, e.g.
        "Joined target on `company_domain` to `company_directory` on
        `company_domain`.
        `industry` from `industry`: 472 of 521 missing values would be
        filled. 24 left empty: target key not in source. 25 left empty:
        matched source rows disagree. Known values: 4,341 of 4,341 agree.
        ...", or for a count that depends on parents "... up to 474 of 521
        missing values would be filled; 2 depend on values that step_1
        fills. ..."
    """
    target_keys = ', '.join(f'`{column}`' for column in target_key_columns)
    source_keys = ', '.join(f'`{column}`' for column in source_key_columns)
    summary_lines = [
        f'Joined target on {target_keys} to `{source_handle}` on {source_keys}.'
    ]
    # each column's counts with the source column that fills it, paired by
    # position, since both lists follow the planner's order of target_columns
    # e.g. ({"column": "industry", "missing": 521, ...}, "industry")
    for column_result, source_column in zip(column_results, source_columns):
        cause_text = ''.join(
            f' {count:,} left empty: {cause}.'
            for cause, count in column_result.get('causes', {}).items()
        )
        # one line per column, e.g. "`unit_price_usd` from
        # `catalog_price_usd`: 5 of 5 missing values would be filled. Known
        # values: 8 of 8 agree.", with "up to 474 of 521 ...; 2 depend on
        # values that step_1 fills" when parents fill some keys
        summary_lines.append(
            f'`{column_result["column"]}` from `{source_column}`: '
            f'{_write_fill_count_text(column_result, depends_on)}.'
            f'{cause_text} '
            f'{_write_known_values_text(column_result, "join")}'
        )
    return '\n'.join(summary_lines)


def _sends_one_request(request_template: str) -> bool:
    """Tell whether a web lookup step sends one request for all its keys.

    Args:
        request_template: The search query or URL with key column names in
            braces, e.g. "https://airports.example.com/{iata_code}".

    Returns:
        True when the template has no key column in braces, e.g. for
        "https://airports.example.com/europe", which every key shares.
    """
    return all(
        placeholder is None
        for _, placeholder, _, _ in string.Formatter().parse(request_template)
    )


def _join_column_names(columns: list[str], conjunction: str) -> str:
    """Name columns in backticks, joined with commas and a last word.

    Args:
        columns: The column names, e.g. ["unit_price", "quantity"].
        conjunction: The word before the last name, e.g. "or".

    Returns:
        The names, e.g. "`unit_price` or `quantity`", or
        "`account_id`, `instrument_id` and `snapshot_date`" for three names
        joined with "and".
    """
    quoted_names = [f'`{column}`' for column in columns]
    return f' {conjunction} '.join(
        [', '.join(quoted_names[:-1]), quoted_names[-1]]
        if len(quoted_names) > 1
        else quoted_names
    )


def _record_check_result(
    plan_context: Optional[dict],
    tool_name: str,
    step_id: str,
    depends_on: list[str],
    strategy: Literal[
        'source_join', 'target_lookup', 'web_lookup', 'target_compute'
    ],
    args: dict[str, Any],
    check_output: dict[str, Any],
    rows_lf: pl.LazyFrame,
    is_filled_exprs: dict[str, pl.Expr],
) -> None:
    """Record a check call in the plan context, for the plan validators
    and for checks of steps that depend on this one.

    Args:
        plan_context: The planner's context dict, or None outside the
            planner, when nothing is recorded.
        tool_name: The check tool's name, e.g. "check_source_join_step".
        step_id: The step id the planner gave the check, e.g. "step_2".
        depends_on: The step ids the planner gave as the step's parents,
            e.g. ["step_1"].
        strategy: The strategy of the step the tool checks, e.g.
            "source_join", shown in the passing checks of later replies.
        args: The planner's arguments of the call, e.g. {"target_columns":
            ["city"], "key_columns": ["office_id"]}.
        check_output: The reply dict, read for its result and columns.
        rows_lf: The target rows with solantis_idx and the columns the check
            added for its counts, e.g. "__fill_city" for a join.
        is_filled_exprs: Per target column the expression that is True in a
            row the step fills, e.g. {"city": pl.col("city").is_null() &
            pl.col("__fill_city").is_not_null()}.

    Returns:
        None. Appends to plan_context["tool_call_results"][tool_name] one
        dict with call_number, step_id, depends_on, parent_call_numbers,
        strategy, args, result, estimated_confidence, columns and
        filled_row_ids, the ids per column as a UInt32 Series.
    """
    if plan_context is None:
        return
    # the ids of the rows the step would fill, per column, e.g. {"city":
    # Series([3, 8, 11])}
    filled_row_ids = {
        column: (
            rows_lf.filter(is_filled)
            .select('solantis_idx')
            .collect()
            .to_series()
            .cast(pl.UInt32)
        )
        for column, is_filled in is_filled_exprs.items()
    }
    # the order of the call among all check calls of every tool, so the
    # newest check of a step is found across the tools' lists
    call_number = 1 + sum(
        len(records)
        for records in plan_context['tool_call_results'].values()
        if isinstance(records, list)
    )
    # the call_number of each parent's current check, the one this check
    # counted the parent's fills from; the check goes stale once a parent
    # passes a newer check
    current_passed_checks, _ = _find_current_checks(plan_context)
    # per parent step id the call_number of its current check, e.g.
    # {"step_1": 1, "step_2": 2}
    parent_call_numbers = {
        parent_id: current_passed_checks[parent_id]['call_number']
        for parent_id in depends_on
        if parent_id in current_passed_checks
    }
    # one record per check call. The plan validators match a planned step
    # to it by step_id, and checks of later steps read filled_row_ids
    plan_context['tool_call_results'].setdefault(tool_name, []).append(
        {
            'call_number': call_number,
            'step_id': step_id,
            'depends_on': depends_on,
            'parent_call_numbers': parent_call_numbers,
            'strategy': strategy,
            # the args as the planner agent passed them to the check tool
            'args': args,
            'result': check_output['result'],
            # the reply's confidence, None for a failed check, which has none
            'estimated_confidence': check_output.get('estimated_confidence'),
            'columns': check_output['columns'],
            'filled_row_ids': filled_row_ids,
        }
    )


def _find_current_checks(
    plan_context: dict,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Find the current check of every step id, across all check tools.

    A step's current check is its newest check that passed. A failed check
    is a variant of the step that did not work, so it changes nothing, and
    a pass that repeats the current one, with the same args, parents and
    parent checks, changes nothing either. A passing check goes stale when
    a parent step passes a newer check afterwards, since it counted the
    parent's old fills; a stale check is not current, nor are the checks
    of the steps that build on it.

    Args:
        plan_context: The planner's context dict, with the records of every
            check tool in plan_context["tool_call_results"].

    Returns:
        Two values:
        - current_passed_checks: per step id its current record, in the
          order the steps first passed, e.g. {"step_1": {...}, "step_2":
          {...}}. Built anew on every call; the records in plan_context
          are never changed.
        - stale_step_ids: the steps whose newest passing check is stale,
          e.g. {"step_3", "step_5"} after step_2 passed again.
    """
    # every passing record of every tool, oldest call first
    passed_records = sorted(
        (
            record
            for records in plan_context['tool_call_results'].values()
            if isinstance(records, list)
            for record in records
            if record['result'] == 'passed'
        ),
        key=lambda record: record['call_number'],
    )
    # per step id its newest passing record, e.g. {"step_1": <call 1>,
    # "step_2": <call 6>} when step_2 passed at calls 2 and 6 with a change.
    # A later pass of a step replaces the earlier one, and the step keeps
    # its place
    current_passed_checks: dict[str, dict[str, Any]] = {}
    for record in passed_records:
        earlier_record = current_passed_checks.get(record['step_id'])
        # a pass with the same args, parents and parent checks repeats the
        # earlier one, so the earlier record stays and the steps depending
        # on it do not go stale
        is_repeat = earlier_record is not None and all(
            record[field] == earlier_record[field]
            for field in ('args', 'depends_on', 'parent_call_numbers')
        )
        if not is_repeat:
            current_passed_checks[record['step_id']] = record

    # --- Drop the stale checks ---
    # in call order, so a parent is judged before the children that used
    # it, and a child of a dropped parent is dropped too
    stale_step_ids: set[str] = set()
    for record in sorted(
        current_passed_checks.values(), key=lambda record: record['call_number']
    ):
        # stale when a parent has no current check any more, or a newer one
        # than the check this record used, e.g. step_3 used step_2's call 2
        # and step_2's current check is call 6
        is_stale = any(
            current_passed_checks.get(parent_id, {}).get('call_number')
            != used_call_number
            for parent_id, used_call_number in record[
                'parent_call_numbers'
            ].items()
        )
        if is_stale:
            del current_passed_checks[record['step_id']]
            stale_step_ids.add(record['step_id'])
    return current_passed_checks, stale_step_ids


def _read_parent_fills(
    plan_context: Optional[dict], step_id: str, depends_on: list[str]
) -> tuple[Optional[str], dict[str, pl.Series], dict[str, list[str]], set[str]]:
    """Read which cells a checked step's parents fill, from their current
    checks, as `_find_current_checks` finds them.

    Args:
        plan_context: The planner's context dict, or None outside the
            planner, when no parent can be read.
        step_id: The id of the step being checked, e.g. "step_3".
        depends_on: The ids of its parents, e.g. ["step_1", "step_2"].

    Returns:
        Four values:
        - error: None when every parent can be used, else the sentence the
          tool returns to the planner instead of checking, e.g. "step_1
          has no passing check. ..." for a parent that never passed, or
          "step_3 needs a new check before this step can use it. ..." for
          a parent whose check is stale.
        - parent_fills: per column the ids of the rows the parents fill,
          e.g. {"unit_price": Series([1, 5]), "quantity": Series([6, 7,
          8])}; {} with an error or when no parent fills a cell.
        - parent_steps: per column the parent step_ids that fill it, e.g.
          {"unit_price": ["step_1"]}; {} with an error or when no parent
          fills a cell.
        - estimated_columns: the set of columns in which a parent's fills
          are estimated, e.g. {"context_window_tokens"}. That is when the
          parent is a web lookup that tested a sample of keys, or its fills
          wait for a value its own parent fills or estimates. Empty with an
          error or when every parent's fills are exact.
    """
    if plan_context is None or not depends_on:
        return None, {}, {}, set()
    if step_id in depends_on:
        return (
            f'{step_id} cannot wait for itself. Leave it out of depends_on.',
            {},
            {},
            set(),
        )
    # per parent id its current check, e.g. {"step_1": {...}}; a parent that
    # never passed, or whose check is stale, is left out
    current_passed_checks, stale_step_ids = _find_current_checks(plan_context)
    newest_records = {
        parent_id: current_passed_checks[parent_id]
        for parent_id in depends_on
        if parent_id in current_passed_checks
    }
    # a parent is stale when its own parent passed a newer check after it
    # was checked, e.g. step_5 depends on step_3, which depends on step_2,
    # and step_2 passed again after step_3 was checked; step_3 must be
    # checked again before step_5 can use its fills
    stale_parents = [
        parent_id for parent_id in depends_on if parent_id in stale_step_ids
    ]
    if stale_parents:
        # e.g. "step_3" or "step_3 and step_5"
        stale_parents_text = _join_step_ids(stale_parents)
        need_verb = 'needs' if len(stale_parents) == 1 else 'need'
        return (
            f'{stale_parents_text} {need_verb} a new check before this step '
            f'can use {"it" if len(stale_parents) == 1 else "them"}. Check '
            f'{stale_parents_text} again first, then check this step again.',
            {},
            {},
            set(),
        )
    parent_steps_without_pass = [
        parent_id for parent_id in depends_on if parent_id not in newest_records
    ]
    if parent_steps_without_pass:
        # e.g. "step_1 and step_2"
        parent_steps_text = _join_step_ids(parent_steps_without_pass)
        verb = 'has' if len(parent_steps_without_pass) == 1 else 'have'
        return (
            f'{parent_steps_text} {verb} no passing check. Check '
            f'{parent_steps_text} first, then check this step again. If '
            f'{parent_steps_text} cannot pass, change this step so it no '
            f'longer needs {parent_steps_text}, and check it again.',
            {},
            {},
            set(),
        )
    # every parent passed its own check, so their fills count. Per column
    # the row id lists of every parent that fills it, and those parents
    row_id_lists: dict[str, list[pl.Series]] = {}
    parent_steps: dict[str, list[str]] = {}
    estimated_columns: set[str] = set()
    for parent_id in depends_on:
        parent_record = newest_records[parent_id]
        # the parent's columns whose counts are estimated, e.g. a sampled
        # web lookup, so the cells it fills there are estimated too
        parent_estimated_columns = {
            column_result['column']
            for column_result in parent_record['columns']
            if column_result.get('estimated')
        }
        for column, row_ids in parent_record['filled_row_ids'].items():
            row_id_lists.setdefault(column, []).append(row_ids)
            if len(row_ids):
                parent_steps.setdefault(column, []).append(parent_id)
                if column in parent_estimated_columns:
                    estimated_columns.add(column)
    # per column its parents' id lists joined into one Series, ids in more
    # than one list kept once and in order, e.g. [3, 4] and [4, 9] into
    # [3, 4, 9]. parent_fills and parent_steps are both {} when no parent
    # fills any cell
    parent_fills = {
        column: pl.concat(lists).unique().sort()
        for column, lists in row_id_lists.items()
    }
    return None, parent_fills, parent_steps, estimated_columns


def _mark_parent_fills(
    target_lf: pl.LazyFrame,
    parent_fills: dict[str, pl.Series],
    columns: list[str],
) -> pl.LazyFrame:
    """Add to the target one flag per column that is True in the rows a
    parent step fills.

    Args:
        target_lf: The target dataset, with solantis_idx.
        parent_fills: Per column the ids of the rows the parents fill, from
            `_read_parent_fills`, e.g. {"unit_price": Series([1, 5])}.
        columns: The columns the check reads or fills, each getting a flag,
            e.g. ["market_value", "unit_price", "quantity"].

    Returns:
        The target with a "__parent_filled_<column>" column per column,
        False everywhere for a column no parent fills, e.g.
        "__parent_filled_unit_price" True in rows 1 and 5.
    """
    # implode turns the ids into one list value, so is_in checks each row's
    # id against the whole list, e.g. Series([1, 5]) into Series([[1, 5]])
    return target_lf.with_columns(
        (
            pl.col('solantis_idx').is_in(parent_fills[column].implode())
            if column in parent_fills
            else pl.lit(False)
        ).alias(f'__parent_filled_{column}')
        for column in dict.fromkeys(columns)
    )


def _mark_estimated_columns(
    column_results: list[dict[str, Any]],
    estimated_columns: set[str],
    input_columns: dict[str, list[str]],
) -> None:
    """Mark a target column's counts as estimated when they depend on
    a parent step's estimated fills.

    That is the case when a parent fills some of the column's cells with
    an estimated count, or fills one of the column's input columns, a key
    or formula input, with an estimated count.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them.
        estimated_columns: The columns in which a parent's fills are
            estimated, from `_read_parent_fills`, e.g.
            {"context_window_tokens"}.
        input_columns: Per target column the columns the step uses to fill
            it, its keys or formula inputs, e.g. {"market_value":
            ["unit_price", "quantity"]}.

    Returns:
        None. Adds "estimated": True to the counts dict of each marked
        column, e.g. {"column": "market_value", "missing": 5, ...,
        "estimated": True}. The tool then returns these dicts to the planner
        agent in the JSON field `columns`, and `_record_check_result` stores
        them in plan_context["tool_call_results"], where the checks of child
        steps read the flag from.
    """
    for column_result in column_results:
        column = column_result['column']
        # the step leaves out the cells a parent is estimated to fill, or
        # fills cells from values a parent is estimated to fill
        if column in estimated_columns or any(
            input_column in estimated_columns
            for input_column in input_columns.get(column, [])
        ):
            column_result['estimated'] = True


def _add_passed_check_statuses_to_reply(
    check_output: dict[str, Any], plan_context: Optional[dict], step_id: str
) -> None:
    """Add to the current check's reply every step that passed its check
    so far, earlier steps and the current one if it passed, and the values
    those steps leave missing, so the planner agent sees where it stands
    without checking a step again. A passing check that makes the checks
    of steps depending on it stale also asks for those steps to be checked
    again.

    Reads the records in plan_context and changes nothing there.

    Args:
        check_output: The reply dict of the check tool that calls this
            function. The tool records its own call first, so its step is
            among the passing checks when it passed.
        plan_context: The planner's context dict, or None outside the
            planner, when nothing is added.
        step_id: The id of the step the calling tool checked, e.g.
            "step_2".

    Returns:
        None. Adds to check_output "passing_checks_so_far", one dict per
        step whose current check passed, in the order the steps first
        passed, e.g. {"step_id": "step_1", "strategy": "target_lookup",
        "depends_on": [], "target_columns": ["unit_price"], "key_columns":
        ["instrument_id"], "filled": 2, "missing": 2,
        "estimated_confidence": 0.67}, and "still_missing", per column the
        values left after those steps, only columns with any, e.g.
        {"cost_basis": 3}, or {} when nothing is left. For a passing check
        with stale steps depending on it, the action ends with e.g.
        "step_3 and step_5 depend on this step and were checked before this
        change. Check them again."
    """
    if plan_context is None:
        return
    # the current check of every step that has one, so without the steps
    # that never passed and those whose check went stale. A list of check
    # records as `_record_check_result` writes them, in the order the steps
    # first passed, e.g. [{"call_number": 1, "step_id": "step_1", ...,
    # "filled_row_ids": {...}}, {"call_number": 2, "step_id": "step_2", ...}]
    current_passed_checks, stale_step_ids = _find_current_checks(plan_context)
    passing_records = list(current_passed_checks.values())

    # --- Steps to check again ---
    # the stale steps that depend on this step, directly or through other
    # stale steps, e.g. step_3 depends on step_2 and step_5 on step_3
    if check_output['result'] == 'passed' and stale_step_ids:
        # the passing records of the stale steps, oldest call first, so a
        # parent always comes before the steps depending on it
        stale_records = sorted(
            (
                record
                for records in plan_context['tool_call_results'].values()
                if isinstance(records, list)
                for record in records
                if record['step_id'] in stale_step_ids
                and record['result'] == 'passed'
            ),
            key=lambda record: record['call_number'],
        )
        # per stale step id its parents in its newest passing record, the
        # one that went stale; the key is the record's step_id and the value
        # its depends_on, e.g. {"step_3": ["step_1", "step_2"], "step_5":
        # ["step_3"]}. A newer record of a step overwrites an older one
        stale_depends_on: dict[str, list[str]] = {}
        for record in stale_records:
            stale_depends_on[record['step_id']] = record['depends_on']
        # this step and every stale step depending on it, collected in call
        # order, e.g. {"step_2"}, then step_3 joins since it depends on
        # step_2, then step_5 since it depends on step_3
        dependent_step_ids = {step_id}
        for stale_id, parent_ids in stale_depends_on.items():
            if dependent_step_ids & set(parent_ids):
                dependent_step_ids.add(stale_id)
        steps_to_check_again = sorted(dependent_step_ids - {step_id})
        if steps_to_check_again:
            is_one_step = len(steps_to_check_again) == 1
            check_output['action'] += (
                f' {_join_step_ids(steps_to_check_again)} '
                f'{"depends" if is_one_step else "depend"} on this step and '
                f'{"was" if is_one_step else "were"} checked before this '
                f'change. Check {"it" if is_one_step else "them"} again.'
            )

    # --- Passing checks so far ---
    # per step its id, strategy and parents, the args as the planner agent
    # passed them, and its counts over all its columns
    passing_checks = []
    for record in passing_records:
        passing_check = {
            'step_id': record['step_id'],
            'strategy': record['strategy'],
            'depends_on': record['depends_on'],
            **record['args'],
            'filled': sum(result['filled'] for result in record['columns']),
            'missing': sum(result['missing'] for result in record['columns']),
        }
        if any(result.get('estimated') for result in record['columns']):
            passing_check['estimated'] = True
        passing_check['estimated_confidence'] = record['estimated_confidence']
        passing_checks.append(passing_check)
    check_output['passing_checks_so_far'] = passing_checks

    # --- Values still missing ---
    # per column the distinct rows all passing steps fill, so two steps on
    # one column never count a cell twice
    rows_filled_per_column: dict[str, set[int]] = {}
    for record in passing_records:
        for column, row_ids in record['filled_row_ids'].items():
            rows_filled_per_column.setdefault(column, set()).update(
                row_ids.to_list()
            )
    # each column's missing count in the dataset minus those rows, only the
    # columns with values left, e.g. {"cost_basis": 3}
    still_missing = {}
    for column, missing_count in plan_context.get('missing_counts', {}).items():
        left_count = missing_count - len(
            rows_filled_per_column.get(column, set())
        )
        if left_count > 0:
            still_missing[column] = left_count
    check_output['still_missing'] = still_missing


def _judge_step_check(
    column_results: list[dict],
    strategy: Literal[
        'source_join', 'target_lookup', 'web_lookup', 'target_compute'
    ],
    source_handle: Optional[str] = None,
    key_columns: Optional[list[str]] = None,
    request_template: Optional[str] = None,
    notes: str = '',
    parent_steps: Optional[dict[str, list[str]]] = None,
) -> tuple[str, str]:
    """Decide whether a checked step can be planned as called and write
    what the planner does next.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them.
        strategy: The step's strategy, e.g. "source_join".
        source_handle: The source a source_join step reads, e.g.
            "supplier_catalog", or None for a lookup.
        key_columns: The key columns of a target_lookup step, e.g.
            ["instrument_id", "snapshot_date"], or None for a join.
        request_template: The search query or URL of a web_lookup step,
            e.g. "{iata_code} airport elevation", or None for the others.
        notes: What a passed step could improve, from
            `_write_web_lookup_notes`, or "" when nothing applies.
        parent_steps: Per column the parent step_ids that fill it, from
            `_read_parent_fills`, e.g. {"quantity": ["step_1"]}, named when
            they leave a column nothing to fill; None or {} without parents.

    Returns:
        The result and the action, e.g. ("passed", "This step can go into
        your plan unchanged. 148 values are still missing after this step
        ...") or ("failed", "This join does not give the values of
        `unit_price_usd`, ...").

    Raises:
        ValueError: For a strategy without a check tool.
    """
    # the parts that go into the action's sentences, e.g. "{step_name} fills
    # none of its 4 missing values", "only 1 of 11 known values agree with
    # {source_reference}", "look for another way: {other_ways}"
    if strategy == 'source_join':
        step_name = 'this join'
        source_reference = f'`{source_handle}`'
        other_ways = (
            'another key, another source column, another source file, the '
            'target itself or the web'
        )
    elif strategy == 'target_lookup':
        step_name = 'this lookup'
        keys_text = _join_column_names(key_columns or [], conjunction='and')
        source_reference = f'other rows sharing the same {keys_text}'
        other_ways = 'another key, a source file or the web'
    elif strategy == 'web_lookup':
        step_name = 'this web lookup'
        source_reference = f'the results of `{request_template}`'
        other_ways = 'another web source or another search, or another strategy'
    elif strategy == 'target_compute':
        step_name = 'this computation'
        # each column is compared with its own formula, set in the loop
        source_reference = ''
        other_ways = 'a source file, a lookup in the target or the web'
    else:
        raise ValueError(f'no check tool for strategy {strategy!r}')

    # --- Columns the step cannot fill unchanged ---
    # each failed column with the reason, e.g. {"restocked_on":
    # "`restocked_on`: only 0 of 10 known values agree with
    # `supplier_catalog`."}
    failure_reasons = {}
    columns_with_disagreeing_known_values = set()
    # per column without a missing value for this step, its reason without
    # the period, e.g. "step_1 already fills every missing value in
    # `quantity`"; it fails, but needs no other way to be filled
    nothing_left_reasons = {}
    for column_result in column_results:
        column = column_result['column']
        known_compared_count = column_result['known_compared']
        known_agreeing_count = column_result['known_agreeing']
        if column_result['missing'] == 0:
            # the parents that fill this column, or [] when it had no
            # missing value in the data to begin with
            column_parents = (parent_steps or {}).get(column, [])
            nothing_left_reasons[column] = (
                f'{_join_step_ids(column_parents)} already '
                f'{"fills" if len(column_parents) == 1 else "fill"} every '
                f'missing value in `{column}`'
                if column_parents
                else f'`{column}` has no missing value'
            )
            failure_reasons[column] = f'{nothing_left_reasons[column]}.'
            continue
        # with enough known values, under 95 percent agreeing means the
        # step's values differ from the target's
        if known_compared_count >= MIN_KNOWN_VALUES_COMPARED:
            values_disagree = (
                known_agreeing_count / known_compared_count
                < KNOWN_VALUES_AGREEMENT_SHARE
            )
        # with only one or two known values, one that disagrees fails the
        # column, since it is the only evidence there is and it says the
        # step's values differ
        else:
            values_disagree = known_agreeing_count < known_compared_count
        # a web lookup column fails when too few tested missing keys got a
        # value. A page all keys share needs only one found, since it is one
        # request, and a request per key needs half its tested missing keys
        missing_tested_count = column_result.get('missing_values_tested', 0)
        missing_found_count = column_result.get('missing_values_found', 0)
        if strategy == 'web_lookup' and missing_tested_count:
            sends_one_request = _sends_one_request(request_template or '')
            min_found_count = (
                1
                if sends_one_request
                # half of the tested missing keys, e.g. 4 of 8
                else math.ceil(
                    missing_tested_count * PER_KEY_SOURCE_MIN_FOUND_SHARE
                )
            )
            # which keys were tested, so the planner sees a small count is a
            # sample on purpose, e.g. "this check tested a random sample of 8
            # of the 120 keys with a missing `x`"
            missing_to_look_up_count = column_result[
                'missing_values_to_look_up'
            ]
            if missing_tested_count < missing_to_look_up_count:
                tested_text = (
                    f'this check tested a random sample of '
                    f'{missing_tested_count} of the '
                    f'{missing_to_look_up_count:,} keys with a missing '
                    f'`{column}`'
                )
            else:
                tested_text = (
                    f'this check tested all {missing_tested_count} keys with '
                    f'a missing `{column}`'
                )
            # the reason gives the count needed, so the planner knows how
            # far the step fell short
            if missing_found_count < min_found_count and sends_one_request:
                failure_reasons[column] = (
                    f'`{column}`: {tested_text}, and {step_name} found the '
                    'value for none of them.'
                )
                continue
            if missing_found_count < min_found_count:
                failure_reasons[column] = (
                    f'`{column}`: {tested_text}, and {step_name} found the '
                    f'value for only {missing_found_count}. A step with one '
                    f'request per key needs at least {min_found_count} of '
                    f'the {missing_tested_count}.'
                )
                continue
        # a target compute column also says why it fills none, its inputs
        # are empty, its formula gives no value, or both, e.g. ", because
        # the input columns `unit_price` or `quantity` are empty in all of
        # them"
        causes_text = ''
        if strategy == 'target_compute':
            formula_text = f'`{column_result["formula"]}`'
            source_reference = f'the output of {formula_text}'
            causes = column_result.get('causes', {})
            input_empty_count = causes.get('formula input empty', 0)
            no_value_count = causes.get('formula gives no value', 0)
            empty_inputs = list(column_result.get('empty_inputs', {}))
            input_columns_text = (
                f'the input column{"" if len(empty_inputs) == 1 else "s"} '
                f'{_join_column_names(empty_inputs, conjunction="or")} '
                f'{"is" if len(empty_inputs) == 1 else "are"} empty'
            )
            no_value_text = f'{formula_text} gives no value for'
            if input_empty_count and no_value_count:
                causes_text = (
                    f', because {input_columns_text} in '
                    f'{input_empty_count:,} of them, and {no_value_text} the '
                    f'other {no_value_count:,}'
                )
            elif input_empty_count:
                causes_text = f', because {input_columns_text} in all of them'
            elif no_value_count:
                causes_text = (
                    f', because {no_value_text} them, although their inputs '
                    'have values'
                )
        # "only 0 of 5 agree" reads oddly, so none agreeing gets its own
        # wording, e.g. "no known value agrees with `catalog` (0 of 5)"
        disagreement_text = (
            f'no known value agrees with {source_reference} '
            f'(0 of {known_compared_count:,})'
            if known_agreeing_count == 0
            else f'only {known_agreeing_count:,} of {known_compared_count:,} '
            f'known values agree with {source_reference}'
        )
        if values_disagree:
            columns_with_disagreeing_known_values.add(column)
        # a step that gives none of a column's missing values a value
        # cannot fill the column. A target compute column adds its
        # disagreeing known values, so a wrong formula is not hidden behind
        # empty inputs
        if column_result['filled'] == 0:
            failure_reasons[column] = (
                f'`{column}`: {step_name} fills none of its '
                f'{column_result["missing"]:,} missing values{causes_text}'
                + (
                    f', and {disagreement_text}.'
                    if strategy == 'target_compute' and values_disagree
                    else '.'
                )
            )
        # known values that disagree mean the values the step fills would
        # be wrong too
        elif values_disagree:
            failure_reasons[column] = f'`{column}`: {disagreement_text}.'

    # --- Passed ---
    # the step goes into the plan unchanged, and the values it leaves
    # missing are named so the planner looks for another step for them
    if not failure_reasons:
        # the sentences after the opener and the notes, on the values still
        # missing and where the results go
        closing_sentences = []
        still_missing_counts = {
            column_result['column']: column_result['cells_not_filled_count']
            for column_result in column_results
            if column_result['cells_not_filled_count']
        }
        # a web lookup that tested only a sample of keys estimates its
        # counts, so the action says "About 47 values" instead of "47 values"
        is_estimate = any(
            # we are dealing with a sample only when the values that were
            # looked up are fewer than the full values to be looked up
            column_result.get('missing_values_tested', 0)
            < column_result.get('missing_values_to_look_up', 0)
            for column_result in column_results
        )
        if still_missing_counts:
            per_column_text = ', '.join(
                f'{count:,} in `{column}`'
                for column, count in still_missing_counts.items()
            )
            still_missing_count = sum(still_missing_counts.values())
            # one value still missing reads in the singular, e.g. "1 value
            # is still missing ... fill it", estimated or not
            is_one_value = still_missing_count == 1
            values_text = (
                '1 value is'
                if is_one_value
                else f'{still_missing_count:,} values are'
            )
            them_text = 'it' if is_one_value else 'them'
            closing_sentences.append(
                f'{"About " if is_estimate else ""}{values_text} still '
                f'missing after this step: {per_column_text}.'
            )
            # a target compute step leaves values with empty inputs that an
            # earlier step may fill, e.g. "3 of them have an empty
            # `unit_price` or `quantity`. ..."; 0 for the other strategies
            input_empty_count = (
                sum(
                    column_result.get('causes', {}).get(
                        'formula input empty', 0
                    )
                    for column_result in column_results
                )
                if strategy == 'target_compute'
                else 0
            )
            if input_empty_count:
                # every input column empty in at least one missing cell of
                # any target column, each once, e.g. ["unit_price",
                # "quantity", "cost_basis"]
                empty_input_columns = list(
                    dict.fromkeys(
                        name
                        for column_result in column_results
                        for name in column_result.get('empty_inputs', {})
                    )
                )
                empty_inputs_text = _join_column_names(
                    empty_input_columns, conjunction='or'
                )
                # e.g. "3 of them have an empty `cost_basis`", or "It has an
                # empty `cost_basis`" for the one value still missing
                has_empty_text = (
                    'It has'
                    if is_one_value
                    else f'{input_empty_count:,} of them '
                    f'{"has" if input_empty_count == 1 else "have"}'
                )
                inputs_text = (
                    'this input'
                    if len(empty_input_columns) == 1
                    else 'these inputs'
                )
                closing_sentences.append(
                    f'{has_empty_text} an empty {empty_inputs_text}. Explore '
                    f'whether another step can fill {inputs_text}. If one '
                    'can, plan and check it, then check this step again with '
                    'its id in `depends_on`.'
                )
            # the values still missing for another reason than an empty
            # input, all of them for the other strategies
            other_missing_count = still_missing_count - input_empty_count
            if other_missing_count == still_missing_count:
                closing_sentences.append(
                    f'Check whether another step can fill {them_text}. If '
                    'one can, plan it.'
                )
            elif other_missing_count:
                closing_sentences.append(
                    'Check whether another step can fill the other '
                    f'{other_missing_count:,}. If one can, plan it.'
                )
            stays_text = (
                'it stays missing and needs'
                if is_one_value
                else 'they stay missing and need'
            )
            closing_sentences.append(
                f'If none can, {stays_text} nothing more from you. Do not add '
                f'{them_text} to `columns_not_filled`, which is only for '
                'columns where no step fills a single missing value.'
            )
        # the summary holds counted evidence for the step's observation
        # fields, along with what the planner found while exploring
        closing_sentences.append(
            "Include this check's results in the step's "
            '`target_observations` and `source_observations`, along with '
            'what you found while exploring.'
        )
        closing_text = ' '.join(closing_sentences)
        # with notes the step passed but can likely be made better or
        # cheaper, so the opener asks the planner to read them first, and
        # opener, notes and the rest are paragraphs of their own
        if notes:
            opener = (
                'This step passed the check, but it can likely be improved. '
                'Read the notes that follow and improve the step where you '
                'can.'
            )
            return 'passed', '\n\n'.join([opener, notes, closing_text])
        return (
            'passed',
            f'This step can go into your plan unchanged. {closing_text}',
        )

    # --- Failed ---
    # columns with nothing left leave the step with their own sentences, so
    # the advice below covers only the columns that failed for their own
    # reason
    for column in nothing_left_reasons:
        del failure_reasons[column]
    if not failure_reasons:
        nothing_left_text = ' '.join(
            f'{reason}.' for reason in nothing_left_reasons.values()
        )
        # every column of the step has nothing left, so the step leaves the
        # plan
        if len(nothing_left_reasons) == len(column_results):
            return 'failed', (
                f'This step has nothing left to fill. {nothing_left_text} '
                'Leave it out of your plan.'
            )
        # the other columns passed, so only these columns leave the step
        nothing_left_columns_text = _join_column_names(
            list(nothing_left_reasons), conjunction='and'
        )
        verb = 'has' if len(nothing_left_reasons) == 1 else 'have'
        return 'failed', (
            f'{nothing_left_columns_text} {verb} nothing left to fill in this '
            f'step. {nothing_left_text} Take {nothing_left_columns_text} out '
            'of this step and call this check again with the other columns.'
        )
    # other columns failed too, so each column with nothing left is named
    # and taken out first, e.g. "step_1 already fills every missing value in
    # `quantity`, so take it out of this step. "
    take_out_text = ''.join(
        f'{reason}, so take the column out of this step. '
        for reason in nothing_left_reasons.values()
    )
    failed_columns_text = ', '.join(f'`{column}`' for column in failure_reasons)
    reasons_text = ' '.join(failure_reasons.values())
    # every column that still had missing values failed
    every_column_failed = len(failure_reasons) == len(column_results) - len(
        nothing_left_reasons
    )
    # the last sentence of every failed action, so the planner records a
    # column as not fillable only when it has no way to fill it
    not_fillable_text = (
        'Only when you find no other way to fill a column, plan no step for '
        'it and record it in `columns_not_filled`, with its line from this '
        "check's summary as its reason."
    )

    # a target compute column can be fixed in two ways, so the action
    # names the fixes that fit its failed columns, then the option to take
    # them out, then the other ways
    if strategy == 'target_compute':
        failed_results = [
            column_result
            for column_result in column_results
            if column_result['column'] in failure_reasons
        ]
        # True if a target column fails this check because none of its
        # missing values can be filled, and some of these rows have at least
        # one empty input column
        has_empty_inputs = any(
            column_result['filled'] == 0
            and 'formula input empty' in column_result.get('causes', {})
            for column_result in failed_results
        )
        # True if a target column fails this check because its formula
        # computes values that disagree with the known ones, or computes no
        # value where the column is missing although every input has a value
        has_wrong_formula = any(
            column_result['column'] in columns_with_disagreeing_known_values
            or 'formula gives no value' in column_result.get('causes', {})
            for column_result in failed_results
        )
        fix_sentences = []
        if has_empty_inputs:
            fix_sentences.append(
                'For a column with empty inputs, add another step that fills '
                "those inputs first, then name it in this step's `depends_on`."
            )
        if has_wrong_formula:
            fix_sentences.append(
                'For a column whose formula gives no value or wrong values, '
                'correct its formula in this step.'
            )
        sentences_if_check_failed = [
            (
                f'{step_name.capitalize()} does not give the values of '
                f'{failed_columns_text}.'
                if every_column_failed
                else f'{failed_columns_text} cannot be filled this way.'
            ),
            reasons_text,
        ]
        if fix_sentences:
            sentences_if_check_failed.append(
                'Depending on what the target and the sources hold, '
                f'{"these fixes" if len(fix_sentences) > 1 else "this fix"} '
                'may work:'
            )
            sentences_if_check_failed.extend(fix_sentences)
        # with some columns passing, the failed ones can also leave the step
        if not every_column_failed:
            passed_columns = [
                column_result['column']
                for column_result in column_results
                if column_result['column'] not in failure_reasons
                and column_result['column'] not in nothing_left_reasons
            ]
            sentences_if_check_failed.append(
                f'Alternatively, take {failed_columns_text} out of this step '
                'and call this check again with only '
                f'{_join_column_names(passed_columns, conjunction="and")} in '
                '`target_columns`.'
            )
        sentences_if_check_failed.extend(
            [
                'If this target compute step cannot be fixed for a column, '
                f'look for another strategy to fill it: {other_ways}.',
                'Try a fix or another strategy only when your exploration '
                'suggests it can work.',
                not_fillable_text,
            ]
        )
        return 'failed', take_out_text + ' '.join(sentences_if_check_failed)

    # every column failed, so the planner looks for another way to fill
    # them and records a column as not fillable only when there is none
    if every_column_failed:
        # "fill it" for one failed column, "fill them" for several
        failed_columns_word = 'it' if len(failure_reasons) == 1 else 'them'
        return 'failed', (
            f'{take_out_text}{step_name.capitalize()} does not give the '
            f'values of {failed_columns_text}. {reasons_text} Look for '
            f'another way to fill {failed_columns_word}: {other_ways}, and '
            f'check that step. {not_fillable_text}'
        )
    # some columns failed, so the planner checks the step again without
    # them and looks for another way to fill the failed ones
    return 'failed', (
        f'{take_out_text}{failed_columns_text} cannot be filled this way. '
        f'{reasons_text} Take {failed_columns_text} out of this step and call '
        'this check again with the other columns. Then look for another way '
        f'to fill {failed_columns_text}: {other_ways}. {not_fillable_text}'
    )


def _read_row_causes(row: dict, target_columns: list[str]) -> dict[str, str]:
    """Read why a picked row's cells stay empty after the step.

    Args:
        row: A picked row with a "__cause_<column>" column per target
            column, which holds the cause where the step leaves the cell
            empty and null elsewhere, e.g. {"department_id": "D12",
            "manager_name": None, "__cause_manager_name": "target key not
            in source"}.
        target_columns: The target columns the step fills.

    Returns:
        Per target column the step leaves empty in this row its cause, e.g.
        {"manager_name": "target key not in source"}.
    """
    return {
        column: row[f'__cause_{column}']
        for column in target_columns
        if row[f'__cause_{column}'] is not None
    }


def _pick_still_missing_rows(
    rows_with_causes_lf: pl.LazyFrame,
    target_columns: list[str],
    example_target_columns: list[str],
    key_columns: list[str],
    example_builder_columns: list[str],
    causes: tuple[str, ...],
) -> list[dict]:
    """Pick rows a step leaves empty, every cause in at least one row.

    Args:
        rows_with_causes_lf: The target rows as the step sees them, with a
            "__cause_<column>" column per target column, which holds the
            cause where the step leaves the cell empty and null elsewhere.
        target_columns: The target columns the step fills.
        example_target_columns: The target dataset's columns an example
            shows in its "target" part, e.g. ["department_id",
            "manager_name"] for a join on department_id. The example's
            other part, e.g. the source values, follows from them.
        key_columns: The columns that make a row's key, for one row per
            key, or [] for a step without a key.
        example_builder_columns: The columns the tool's example builder
            reads from a row, e.g. for a join the key and target columns,
            the "__fill_<column>" values and the parent flags.
        causes: The step's causes, e.g. JOIN_NOT_FILLED_CAUSES; there are
            never more than 5.

    Returns:
        Up to 5 rows with at least one cause, in file order, as dicts of
        example_builder_columns and the cause columns. Each cause that
        some row has shows in at least one of them, and random rows with
        any cause make up the five.
    """
    cause_columns = [f'__cause_{column}' for column in target_columns]
    # True in a row where the step leaves at least one target cell empty
    leaves_a_cell_empty = pl.any_horizontal(
        pl.col(cause_column).is_not_null() for cause_column in cause_columns
    )
    # the rows the step leaves a cell empty in, numbered in file order, so
    # the picks can be told apart and returned in that order
    candidates_lf = rows_with_causes_lf.with_row_index('__row_number').filter(
        leaves_a_cell_empty
    )
    # two rows with the same values in example_target_columns give the same
    # example, target part and the rest alike, so only the first is kept
    candidates_lf = candidates_lf.unique(
        subset=example_target_columns, keep='first', maintain_order=True
    )
    # with at least five keys among the candidates, only the first row of
    # each key stays, so the five examples show five different keys; with
    # fewer keys every candidate stays, so five rows can still be shown
    if key_columns:
        one_row_per_key_lf = candidates_lf.unique(
            subset=key_columns, keep='first', maintain_order=True
        )
        key_count = one_row_per_key_lf.select(pl.len()).collect().item()
        if key_count >= CHECK_EXAMPLE_ROW_COUNT:
            candidates_lf = one_row_per_key_lf
    # the candidates with only the columns the picks and the examples need,
    # e.g. __row_number, department_id, manager_name, __fill_manager_name,
    # __cause_manager_name; dict.fromkeys drops a column named twice
    candidates_df = candidates_lf.select(
        '__row_number',
        *dict.fromkeys([*example_builder_columns, *cause_columns]),
    ).collect()

    # TODO: the five rows cover every cause once, then fill up at random,
    # so a rare cause shows as often as a common one; showing causes in
    # proportion to their counts may tell the planner agent more
    # one random row per cause that some row has, so every cause shows
    picked_numbers: list[int] = []
    for cause in causes:
        # the rows not picked yet with this cause in any target column
        cause_rows_df = candidates_df.filter(
            pl.any_horizontal(
                pl.col(cause_column) == cause for cause_column in cause_columns
            ),
            ~pl.col('__row_number').is_in(picked_numbers),
        )
        # when rows with this cause are left, draw one at random and add
        # its row number to the picks
        if cause_rows_df.height:
            picked_numbers.append(cause_rows_df.sample(n=1)['__row_number'][0])
    # the candidates not picked yet, with any cause, which fill up the five
    unpicked_candidates_df = candidates_df.filter(
        ~pl.col('__row_number').is_in(picked_numbers)
    )
    # the rows still needed for five, or all unpicked candidates when there
    # are fewer
    fill_up_count = min(
        CHECK_EXAMPLE_ROW_COUNT - len(picked_numbers),
        unpicked_candidates_df.height,
    )
    picked_numbers += unpicked_candidates_df.sample(n=fill_up_count)[
        '__row_number'
    ].to_list()

    # the picked rows in file order, without their number
    return (
        candidates_df.filter(pl.col('__row_number').is_in(picked_numbers))
        .sort('__row_number')
        .drop('__row_number')
        .to_dicts()
    )


def _build_source_join_example(
    joined_row: dict,
    target_key_columns: list[str],
    target_columns: list[str],
    source_columns: list[str],
    parent_steps: dict[str, list[str]],
) -> dict:
    """Build one example row of a source join step for the planner.

    Args:
        joined_row: A row of the joined frame, as _join_target_to_source
            returns it, e.g. {"sku": "SKU-0004", "unit_price_usd": None,
            "__fill_unit_price_usd": 62.57, ...}.
        target_key_columns: The target columns that find a row's match.
        target_columns: The target columns the step fills.
        source_columns: The source column that fills each target column.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"domain": ["step_1"]}, or {} without parents.

    Returns:
        The row's key and target values, and per source column the value
        the join gives, e.g. {"target": {"sku": "SKU-0004",
        "unit_price_usd": None}, "source": {"catalog_price_usd": 62.57}}.
        Where the source rows of the key disagree, the source column shows
        their different values, e.g. ["Energy", "Software"]. A cell a
        parent fills shows "<filled by step_1>" in target, and a source
        value that waits for a parent's key "<filled once step_1 fills
        domain>".
    """
    # per column a parent fills, the text its cells show, e.g. {"domain":
    # "<filled by step_1>"}
    parent_markers = {
        column: f'<filled by {" or ".join(step_ids)}>'
        for column, step_ids in parent_steps.items()
    }
    # the row's values of all target key columns and all target columns the
    # step fills, leaving out the target's other columns, or the parent's
    # marker where a parent fills the cell
    target_values = {
        column: (
            parent_markers[column]
            if joined_row[f'__parent_filled_{column}']
            else joined_row[column]
        )
        for column in [*target_key_columns, *target_columns]
    }
    # the value each source column gives, read from the fill column of the
    # target column it fills, paired by position like the planner passed
    # them, or a marker when the row's key comes from a parent
    if joined_row['__key_filled_by_parent']:
        key_from_parents_text = ' and '.join(
            f'{" or ".join(parent_steps[column])} fills {column}'
            for column in target_key_columns
            if joined_row[f'__parent_filled_{column}']
        )
        source_values = {
            source_column: f'<filled once {key_from_parents_text}>'
            for source_column in source_columns
        }
    else:
        # per source column what the source holds for this row's key, read
        # from the columns of the target column it fills, paired by position
        # like the planner passed them
        source_values = {}
        for target_column, source_column in zip(target_columns, source_columns):
            conflicting_values = joined_row[
                f'__source_conflicting_values_{target_column}'
            ]
            # the source rows of the key disagree, so all their different
            # values show, e.g. {"industry": ["Energy", "Software"]}
            if conflicting_values is not None:
                source_values[source_column] = conflicting_values
            # else the one value the join fills in, e.g. {"industry":
            # "Energy"}, or null when the source holds none
            else:
                source_values[source_column] = joined_row[
                    f'__fill_{target_column}'
                ]
    return {'target': target_values, 'source': source_values}


def _pick_source_join_examples(
    joined_lf: pl.LazyFrame,
    target_columns: list[str],
    target_key_columns: list[str],
    source_columns: list[str],
    parent_steps: dict[str, list[str]],
    cause_exprs: dict[str, pl.Expr],
) -> tuple[list[dict], list[dict], list[dict]]:
    """Pick example rows of a source join step for the planner.

    Args:
        joined_lf: The target joined to the source, as
            _join_target_to_source returns it.
        target_columns: The target columns the step fills.
        target_key_columns: The target columns that find a row's match.
        source_columns: The source column that fills each target column.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"domain": ["step_1"]}, or {} without parents.
        cause_exprs: Per target column the expression that gives the cause
            of each missing cell the join leaves empty, null elsewhere, as
            _count_source_join_results returns it.

    Returns:
        Rows the join would fill, those it fills from the source now first,
        then those that wait for a parent's key, rows whose known values
        were compared with the source, each as _build_source_join_example
        builds it. And rows the join leaves empty, built the same way with
        the cause per target column after the values.
    """
    # the columns each picked row is read with, the target's key and fill
    # columns, the value the join gives for each target column, the source's
    # conflicting values, and the flags for what the parents fill
    example_columns = list(
        dict.fromkeys(
            target_key_columns
            + target_columns
            + [f'__fill_{column}' for column in target_columns]
            + [
                f'__source_conflicting_values_{column}'
                for column in target_columns
            ]
            + [
                f'__parent_filled_{column}'
                for column in [*target_key_columns, *target_columns]
            ]
            + ['__key_filled_by_parent']
        )
    )

    # --- Rows the join would fill ---
    # a row the join fills has at least one target column that is empty,
    # not filled by a parent, while the join gives it a value
    row_gets_a_value = pl.any_horizontal(
        [
            pl.col(column).is_null()
            & ~pl.col(f'__parent_filled_{column}')
            & pl.col(f'__fill_{column}').is_not_null()
            for column in target_columns
        ]
    )
    fillable_rows_lf = joined_lf.filter(row_gets_a_value)
    # a row the join fills once a parent fills its key, in at least one
    # empty target column
    row_waits_for_parent = pl.col('__key_filled_by_parent') & pl.any_horizontal(
        [
            pl.col(column).is_null()
            # a cell a parent fills itself is the parent's work, not this
            # step's, so it is never shown in this step's filled examples
            & ~pl.col(f'__parent_filled_{column}')
            for column in target_columns
        ]
    )
    waiting_rows_lf = joined_lf.filter(row_waits_for_parent)

    # --- Rows with a known value to compare ---
    known_value_comparable_exprs = []
    known_value_disagrees_exprs = []
    for column in target_columns:
        # True per row where the target holds a value and the join gives
        # one, so the two can be compared
        known_value_comparable = (
            pl.col(f'__known_{column}').is_not_null()
            & pl.col(f'__fill_{column}').is_not_null()
        )
        # True per row where the two values are the same
        known_value_agrees = _build_match_check(
            joined_lf.filter(known_value_comparable),
            f'__known_{column}',
            pl.col(f'__fill_{column}'),
        )
        known_value_comparable_exprs.append(known_value_comparable)
        known_value_disagrees_exprs.append(
            known_value_comparable & ~known_value_agrees
        )
    # a row qualifies when any of its target columns qualifies
    disagreeing_rows_lf = joined_lf.filter(
        pl.any_horizontal(known_value_disagrees_exprs)
    )
    # comparable rows without any disagreeing value, so no row is in both
    agreeing_rows_lf = joined_lf.filter(
        pl.any_horizontal(known_value_comparable_exprs)
        & ~pl.any_horizontal(known_value_disagrees_exprs)
    )

    # --- Picking, one row per key when there are enough keys ---
    picked_rows = []
    for rows_lf in (fillable_rows_lf, disagreeing_rows_lf, agreeing_rows_lf):
        # subset compares rows only on the key and target columns, the ones
        # an example shows, so the examples never show the same row twice;
        # only the first of equal rows is kept
        rows_lf = rows_lf.unique(
            subset=[*target_key_columns, *target_columns],
            keep='first',
            maintain_order=True,
        )
        # the first row of each target key in file order, so five examples
        # show five different keys when at least five have rows
        one_row_per_key_lf = rows_lf.unique(
            subset=target_key_columns, keep='first', maintain_order=True
        )
        key_count = one_row_per_key_lf.select(pl.len()).collect().item()
        if key_count >= CHECK_EXAMPLE_ROW_COUNT:
            rows_lf = one_row_per_key_lf
        picked_rows.append(
            _pick_random_rows(rows_lf, CHECK_EXAMPLE_ROW_COUNT, example_columns)
        )
    filled_rows, disagreeing_rows, agreeing_rows = picked_rows
    # rows filled from the source now show real values, so they come first;
    # rows that wait for a parent only fill up the five, which still beats
    # showing no example at all
    if len(filled_rows) < CHECK_EXAMPLE_ROW_COUNT:
        filled_rows += _pick_random_rows(
            # rows that repeat the key and target columns look the same
            waiting_rows_lf.unique(
                subset=[*target_key_columns, *target_columns],
                keep='first',
                maintain_order=True,
            ),
            CHECK_EXAMPLE_ROW_COUNT - len(filled_rows),
            example_columns,
        )
    # up to three disagreeing rows first, so a failed column shows its
    # evidence, then agreeing ones, so a passing step shows what carried it
    known_rows = (
        disagreeing_rows[:MAX_DISAGREEING_EXAMPLE_ROWS] + agreeing_rows
    )[:CHECK_EXAMPLE_ROW_COUNT]

    filled_examples = [
        _build_source_join_example(
            row,
            target_key_columns,
            target_columns,
            source_columns,
            parent_steps,
        )
        for row in filled_rows
    ]
    known_examples = [
        _build_source_join_example(
            row,
            target_key_columns,
            target_columns,
            source_columns,
            parent_steps,
        )
        for row in known_rows
    ]

    # --- Rows the join leaves empty ---
    # the joined rows with one column per target column that holds the
    # cause where the join leaves the cell empty, e.g. "__cause_industry"
    # holds "target key not in source", and null in every other row
    rows_with_causes_lf = joined_lf.with_columns(
        cause_expr.alias(f'__cause_{column}')
        for column, cause_expr in cause_exprs.items()
    )
    still_missing_rows = _pick_still_missing_rows(
        rows_with_causes_lf=rows_with_causes_lf,
        target_columns=target_columns,
        example_target_columns=[*target_key_columns, *target_columns],
        key_columns=target_key_columns,
        example_builder_columns=example_columns,
        causes=JOIN_NOT_FILLED_CAUSES,
    )
    still_missing_examples = []
    for row in still_missing_rows:
        # the row's target and source values, as the other examples show
        # them
        example = _build_source_join_example(
            joined_row=row,
            target_key_columns=target_key_columns,
            target_columns=target_columns,
            source_columns=source_columns,
            parent_steps=parent_steps,
        )
        # this row's causes, read from its __cause_<column> columns and
        # added to this row's example by target column name, e.g. {"target":
        # {"industry": null}, ..., "cause": {"industry": "target key ..."}}
        example['cause'] = _read_row_causes(
            row=row, target_columns=target_columns
        )
        still_missing_examples.append(example)
    return filled_examples, known_examples, still_missing_examples


@tool
def check_source_join_step(
    step_id: str,
    depends_on: list[str],
    target_columns: list[str],
    target_key_columns: list[str],
    source_handle: str,
    source_key_columns: list[str],
    source_columns: list[str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
    plan_context: Annotated[Optional[dict], InjectedToolArg] = None,
) -> str:
    """Tests a source_join step you are considering, on the full data. Use
    the result to decide whether the step goes into your plan, and to see
    which missing values remain after it. It reads the full target dataset
    and the full source.

    It joins the target to a source on key columns. For each target column
    it counts how many missing values the join would fill, names the cause
    for each one it leaves empty, and compares the target's known values
    with the values the join gives for them.

    You must call it for every source_join step, with the step's columns,
    keys and source as you would write them in the plan. Only a step whose
    result is passed goes into your plan. A step passes only when it fills
    at least one missing value and its known values agree. Agreeing known
    values alone are not enough, since the source can lack every key of
    the missing cells, and then the join has nothing to copy. The summary
    says what the check found, and the action says what to do next.

    Args:
        step_id: The step's id as you write it in the plan, e.g. "step_2".
        depends_on: The ids of the steps this step waits for, as you write
            them in the plan, e.g. ["step_1"], or [] when it waits for none.
        target_columns: The target columns the step fills, e.g.
            ["manager_name"], or several that the same join fills, e.g.
            ["department_name", "manager_name"].
        target_key_columns: The target columns that find a row's match in
            the source, e.g. ["department_id"], or several for a combined
            key, e.g. ["department_id", "location"] when the source lists
            one manager per department and site.
        source_handle: The source the step reads, by its handle from
            `list_sources`, e.g. "departments".
        source_key_columns: The source columns that match
            target_key_columns. source_key_columns and target_key_columns
            are paired by position, so the first source key column matches
            the first target key column, and both have the same length,
            e.g. ["dept_id"] for target_key_columns ["department_id"], or
            ["dept_id", "site"] for ["department_id", "location"].
        source_columns: The source column that fills each target column.
            source_columns and target_columns are paired by position, so
            the first source column fills the first target column, and both
            have the same length, e.g. ["manager"] for target_columns
            ["manager_name"], or ["dept_name", "manager"] for
            ["department_name", "manager_name"].

    Returns:
        JSON with
        - result: "passed" when the step can go into your plan unchanged,
          "failed" when it cannot.
        - estimated_confidence: for a passed result only. How likely the
          values the step fills are right, from 0.0 to 1.0. The more known
          values were compared, the higher it can get. 7 of 7 agreeing give
          0.64, and 100 of 100 give 0.96. So a low value with few known
          values is fine, and a low value with many known values, some
          disagreeing with what this step would fill in, means you should
          check whether the step can be improved.
        - summary: what the check found, one line per target column.
        - action: what to do next.
        - columns: for each target column, what the join would fill, what
          it leaves empty and why, and how its known values agree with the
          source, e.g.
          {"column": "manager_name", "missing": 84, "filled": 71,
          "cells_not_filled_count": 13, "causes": {"target key not in
          source": 9, "matched source rows disagree": 4},
          "known_compared": 316, "known_agreeing": 316}.
          If you list steps in depends_on, missing excludes the cells those
          parent steps fill. filled_using_parent_values holds the count of
          missing values this step can fill only after the parent steps
          have filled their values. When it is above 0, estimated is true,
          since the check counts these cells before the parent's values
          exist and this count holds only if the parent delivers them.
        - example_filled_rows: up to 5 rows the join would fill, for
          missing values with different keys where possible.
        - example_known_rows: up to 5 rows that hold a value and whose key
          has one value in the source.
        - example_still_missing_rows: up to 5 rows the join leaves empty,
          with at least one row for each cause this check found, e.g.
          {"target": {"department_id": "D31", "manager_name": null},
          "source": {"manager": null}, "cause": {"manager_name": "target
          key not in source"}}.
        - passing_checks_so_far: the steps that passed their checks so far,
          this one included when it passed, one entry per step, e.g.
          {"step_id": "step_1", "strategy": "target_lookup", "depends_on":
          [], "target_columns": ["city"], "key_columns": ["office_id"],
          "filled": 12, "missing": 14, "estimated_confidence": 0.71}. When
          you change a step that passed and it passes again, the steps
          that depend on it leave this list until you check them again.
        - still_missing: per column the dataset's missing values minus
          those the steps in passing_checks_so_far fill, this one included
          when it passed, e.g. {"city": 2, "phone": 9, "country": 14}, or
          {} when none are left. A column's count is an estimate when any
          listed step filling it is estimated.
        Each example row shows only the target's key columns and
        target_columns, and the value each source column gives. In this
        row the source column "manager" would fill the empty target column
        "manager_name": {"target": {"department_id": "D12",
        "manager_name": null}, "source": {"manager": "Mara Lind"}}. Where
        the source rows of the key disagree, the source column lists their
        different values, e.g. {"manager": ["Mara Lind", "Tom Berg"]}. A
        cell a parent step fills shows "<filled by step_1>" in target, and
        a source value that waits for a parent "<filled once step_1 fills
        department_id>".
        Returns one sentence naming the problem instead when a column, key
        or source does not exist, or when two paired lists differ in
        length.
    """
    # --- Read the source and validate the arguments ---
    try:
        source = _resolve_source(source_handle, sources_metadata)
    except ValueError as error:
        return str(error)
    if source.source_handle == TARGET_INTERNAL_HANDLE:
        return (
            f'{source_handle!r} is the target itself. A source join reads a '
            'source from `list_sources`.'
        )
    try:
        source_lf = scan_source_file(source.uri)
    except ValueError:
        return f'{source_handle!r} is not a table, so it cannot be joined.'
    args_error = _validate_check_source_join_step_args(
        target_lf,
        source_lf,
        target_columns,
        source_handle,
        target_key_columns,
        source_key_columns,
        source_columns,
    )
    if args_error:
        return args_error

    # --- Read what the parent steps fill ---
    # a sentence when a parent has no passing check, else per column the
    # ids of the rows the parents fill, e.g. {"domain": Series([3])}, and
    # the parent step_ids that fill it, e.g. {"domain": ["step_1"]}, and
    # the columns whose parent fills are estimated
    parent_error, parent_fills, parent_steps, estimated_columns = (
        _read_parent_fills(plan_context, step_id, depends_on)
    )
    if parent_error:
        return parent_error
    # the target with a boolean helper column __parent_filled_<column> per
    # target key and target column, True in the rows where a parent step
    # fills that column and False otherwise
    parent_filled_lf = _mark_parent_fills(
        target_lf, parent_fills, [*target_key_columns, *target_columns]
    )

    # --- Join the target to the source and judge the step ---
    joined_lf = _join_target_to_source(
        parent_filled_lf,
        source_lf,
        target_columns,
        target_key_columns,
        source_key_columns,
        source_columns,
    )
    # count per column what the join fills and leaves empty, decide whether
    # the step passes and what the planner does next, and pick example rows
    column_results, is_filled_exprs, cause_exprs = _count_source_join_results(
        joined_lf, target_columns
    )
    # adds "estimated": True to the counts dict of each column whose count
    # rests on a parent's estimated fills, in the column or a target key;
    # the planner agent gets the flag in `columns`, the record below too
    _mark_estimated_columns(
        column_results,
        estimated_columns,
        input_columns={column: target_key_columns for column in target_columns},
    )
    result, action = _judge_step_check(
        column_results=column_results,
        strategy='source_join',
        source_handle=source_handle,
        parent_steps=parent_steps,
    )
    filled_examples, known_examples, still_missing_examples = (
        _pick_source_join_examples(
            joined_lf,
            target_columns,
            target_key_columns,
            source_columns,
            parent_steps,
            cause_exprs,
        )
    )

    # --- Build the reply and record the check ---
    check_output: dict[str, Any] = {'result': result}
    # the confidence the plan enrichment sets for the step, shown to the
    # planner only for a passed result, since a failed step cannot be planned
    if result == 'passed':
        check_output['estimated_confidence'] = compute_check_confidence(
            column_results, use_rare_match_rule=True
        )
    # one line on the join and one per column with its counts, the text the
    # planner reads to understand the result
    check_output['summary'] = _write_source_join_summary(
        column_results,
        source_handle,
        target_key_columns,
        source_key_columns,
        source_columns,
        depends_on,
    )
    check_output['action'] = action
    check_output['columns'] = column_results
    check_output['example_filled_rows'] = filled_examples
    check_output['example_known_rows'] = known_examples
    check_output['example_still_missing_rows'] = still_missing_examples
    # record the call with its step id, parents, args, result and filled row
    # ids, so the plan validators can match the planned step to it and the
    # checks of later steps know which cells it fills
    _record_check_result(
        plan_context,
        tool_name='check_source_join_step',
        step_id=step_id,
        depends_on=depends_on,
        strategy='source_join',
        args={
            'target_columns': target_columns,
            'target_key_columns': target_key_columns,
            'source_handle': source_handle,
            'source_key_columns': source_key_columns,
            'source_columns': source_columns,
        },
        check_output=check_output,
        # the target rows with the value the join would fill per column in
        # __fill_<column>, which the fill filters below run on
        rows_lf=joined_lf,
        # per target column, the condition the counts above used for the
        # cells this step fills, without the cells parent steps fill, so the
        # record holds exactly those
        is_filled_exprs=is_filled_exprs,
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)


def _validate_check_target_lookup_step_args(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
) -> Optional[str]:
    """Validate the arguments of a check_target_lookup_step call against
    the data.

    Args:
        target_lf: The target dataset.
        target_columns: The target columns the step fills.
        key_columns: The target columns whose shared values make rows hold
            the same values.

    Returns:
        One sentence naming the problem, e.g. "Unknown target column
        'region'. The target has the columns [...].", or None when the
        arguments fit the data.
    """
    if not target_columns or not key_columns:
        return 'target_columns and key_columns need at least one column.'
    target_names = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    for name in [*target_columns, *key_columns]:
        if name not in target_names:
            return (
                f'Unknown target column {name!r}. The target has the columns '
                f'{target_names}.'
            )
    # a key column's missing values cannot be filled from rows that share
    # the key, since the key is what the rows share
    for name in target_columns:
        if name in key_columns:
            return (
                f'{name!r} is in both target_columns and key_columns. A '
                'lookup fills a column from other rows with the same key, '
                'so the key cannot be one of the columns it fills.'
            )
    return None


def _group_target_by_key(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
) -> pl.LazyFrame:
    """Give every target row the values its key group holds.

    A key group is all rows that share the same values in the key columns.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per target and key column, from `_mark_parent_fills`.
        target_columns: The target columns the step fills.
        key_columns: The target columns whose shared values make a group.

    Returns:
        The target rows in file order with these columns added:
        "__key_empty", and for each target column, e.g. "city",
        "__distinct_values_city", how many different values the row's key
        group holds, "__rows_with_value_city", how many of the group's rows
        hold a value, and "__fill_city", the value that fills the cell
        when the group holds exactly one. Empty cells are left out of all
        three. For target column "city" with key "office_id", shown as
        two parts of one frame:

        office_id  city  __key_empty  __distinct_values_city
        K1         Lyon  false        1
        K1         null  false        1
        D1         Bern  false        2
        D1         Genf  false        2
        D1         null  false        2
        X9         null  false        0
        null       null  true         0

        office_id  __rows_with_value_city  __fill_city
        K1         1                       Lyon
        K1         1                       Lyon
        D1         2                       null
        D1         2                       null
        D1         2                       null
        X9         0                       null
        null       0                       null

        The group's distinct values also stay as a sorted list, e.g.
        "__values_city" ["Bern", "Genf"] for D1, null for a row without a
        group. The target's other columns and the group's own columns,
        e.g. "__first_city", stay in the frame too.

        Two True/False columns say what parent steps add:
        - "__key_filled_by_parent": the row's key is empty, and a parent
          fills it.
        - "__any_value_for_key_filled_by_parent_city", per target column:
          a parent fills "city" in at least one row with this row's key,
          so this step can copy that value into this row's empty "city".
    """
    # --- Values per key group ---
    # per target column, the number of different values, the number of
    # rows with a value and the first value, empty cells left out
    distinct_value_exprs = [
        pl.col(column)
        .drop_nulls()
        .n_unique()
        .alias(f'__distinct_values_{column}')
        for column in target_columns
    ]
    rows_with_value_exprs = [
        pl.col(column).count().alias(f'__rows_with_value_{column}')
        for column in target_columns
    ]
    first_value_exprs = [
        pl.col(column).drop_nulls().first().alias(f'__first_{column}')
        for column in target_columns
    ]
    # the group's distinct values as a sorted list, e.g. ["Bern", "Genf"],
    # which the example rows show the planner
    value_list_exprs = [
        pl.col(column).drop_nulls().unique().sort().alias(f'__values_{column}')
        for column in target_columns
    ]
    # per target column, True for a key where a parent step fills at least
    # one of its rows' cells, e.g. a parent fills "city" in one row of D7,
    # so the lookup can copy that value to D7's other empty "city" cells
    parent_value_exprs = [
        pl.col(f'__parent_filled_{column}')
        .any()
        .alias(f'__any_value_for_key_filled_by_parent_{column}')
        for column in target_columns
    ]
    key_groups_lf = (
        target_lf.select(
            key_columns
            + target_columns
            + [f'__parent_filled_{column}' for column in target_columns]
        )
        # a row with an empty key part belongs to no key group
        .drop_nulls(key_columns)
        # one row per key group, e.g. {"office_id": "D1",
        # "__distinct_values_city": 2, "__rows_with_value_city": 2,
        # "__first_city": "Bern", "__values_city": ["Bern", "Genf"],
        # "__any_value_for_key_filled_by_parent_city": False}
        .group_by(key_columns)
        .agg(
            distinct_value_exprs
            + rows_with_value_exprs
            + first_value_exprs
            + value_list_exprs
            + parent_value_exprs
        )
    )

    # --- Target rows with the values of their key group ---
    grouped_lf = (
        # a left join keeps every target row in file order, and a row with
        # an empty key part finds no group, since a null key never matches
        target_lf.join(
            key_groups_lf, on=key_columns, how='left', maintain_order='left'
        ).with_columns(
            pl.any_horizontal(
                [pl.col(column).is_null() for column in key_columns]
            ).alias('__key_empty'),
            # True in every row where at least one key part is filled by a
            # parent step and the rest is there already, so the row has a full
            # key at run time
            (
                # at least one key part is empty in the data now
                pl.any_horizontal(
                    [pl.col(column).is_null() for column in key_columns]
                )
                # and every key part holds a value or a parent fills it, so
                # all rows with a full key once the parents have run
                & pl.all_horizontal(
                    [
                        pl.col(column).is_not_null()
                        | pl.col(f'__parent_filled_{column}')
                        for column in key_columns
                    ]
                )
            ).alias('__key_filled_by_parent'),
        )
    )
    # three expressions per target column for with_columns below
    per_column_exprs = []
    for column in target_columns:
        # the joined distinct value count with fill_null(0) turning the null
        # of a row that found no group into 0, still unevaluated
        distinct_values = pl.col(f'__distinct_values_{column}').fill_null(0)
        per_column_exprs += [
            # alias gives each count its joined column's name, so
            # with_columns replaces that column with the 0-filled one
            distinct_values.alias(f'__distinct_values_{column}'),
            pl.col(f'__rows_with_value_{column}')
            .fill_null(0)
            .alias(f'__rows_with_value_{column}'),
            # when/then takes the group's first value where the distinct
            # count is 1, and gives null in every other row
            pl.when(distinct_values == 1)
            .then(pl.col(f'__first_{column}'))
            .alias(f'__fill_{column}'),
            # a row with an empty key found no key group in the join and got
            # null here, which becomes False
            pl.col(f'__any_value_for_key_filled_by_parent_{column}')
            .fill_null(False)
            .alias(f'__any_value_for_key_filled_by_parent_{column}'),
        ]
    # adds the new fill columns and replaces the two count columns, which
    # gives the frame this function returns
    return grouped_lf.with_columns(per_column_exprs)


def _count_target_lookup_results(
    grouped_lf: pl.LazyFrame, target_columns: list[str]
) -> tuple[list[dict], dict[str, pl.Expr], dict[str, pl.Expr]]:
    """Count for each target column what the lookup fills, why the rest
    stays empty, and how its known values agree with the other rows of
    their key group. A cell a parent step fills is not missing.

    Args:
        grouped_lf: The target rows with the values of their key group, one
            row per target row. Besides the target's columns it holds
            - "__key_empty": True when a part of the row's key is empty.
            - "__key_filled_by_parent": True when a parent fills the empty
              key parts.
            and for each target column, e.g. "cost_basis",
            - "__distinct_values_cost_basis": how many different values the
              row's key group holds, 0 when none.
            - "__rows_with_value_cost_basis": how many of the group's rows
              hold a value.
            - "__fill_cost_basis": the value that fills the cell, null
              unless the group holds exactly one value.
            - "__parent_filled_cost_basis": True where a parent fills the
              cell.
            - "__any_value_for_key_filled_by_parent_cost_basis": True where
              a parent fills the column in a row with the same key.
        target_columns: The target columns the step fills.

    Returns:
        One result per target column, e.g. [{"column": "cost_basis",
        "missing": 3, "filled": 0, "cells_not_filled_count": 3, "causes":
        {"no other row with the same key has a value": 3},
        "known_compared": 9, "known_agreeing": 9}]. "causes" is left out
        when every missing value is filled. filled_using_parent_values and
        estimated are there only when some filled cells depend on a key or
        value a parent fills, which the lookup cannot see yet, so the count
        is an upper bound.
        And per target column the expression this function counts the
        cells the step fills with, True in a row where it fills the cell,
        for the check's record, e.g. {"cost_basis": <expression>}.
        And per target column the expression that gives the cause of each
        missing cell the step leaves empty, null in every other row, for
        the still-missing examples, e.g. {"cost_basis": <expression>}.
    """
    # one expression per target column, and each gives a struct of that
    # column's counts, e.g. {"missing": 3, "filled": 0, ...}
    column_count_exprs = []
    is_filled_exprs = {}
    cause_exprs = {}
    for column in target_columns:
        # --- Outcome of each missing cell ---
        # expression for the column "__distinct_values_cost_basis", which
        # holds per row the number of different values its key group has
        distinct_values = pl.col(f'__distinct_values_{column}')
        # one text label per row, a cause or a fill; the first condition
        # that holds sets it, so each later condition only sees the rows the
        # earlier ones left
        outcome = (
            # the key comes from a parent, an upper bound
            pl.when(pl.col('__key_filled_by_parent'))
            .then(pl.lit('filled using parent values'))
            # excludes keys a parent fills, already labeled above
            .when(pl.col('__key_empty'))
            .then(pl.lit('target key empty'))
            # a key without a value of its own gets one from a parent, an
            # upper bound
            .when(
                (distinct_values == 0)
                & pl.col(f'__any_value_for_key_filled_by_parent_{column}')
            )
            .then(pl.lit('filled using parent values'))
            # excludes keys that get a value from a parent, already labeled
            # above
            .when(distinct_values == 0)
            .then(pl.lit('no other row with the same key has a value'))
            .when(distinct_values > 1)
            .then(pl.lit('other rows with the same key disagree'))
            # the key holds exactly one value
            .otherwise(pl.lit('filled'))
        )
        # a cell a parent fills is not missing for this step
        missing = pl.col(column).is_null() & ~pl.col(
            f'__parent_filled_{column}'
        )
        # the label is set in known cells too, so only missing cells with a
        # filling label count as filled
        is_filled_exprs[column] = missing & outcome.is_in(
            ['filled', 'filled using parent values']
        )
        # the cause of a missing cell the lookup leaves empty, null elsewhere
        cause_exprs[column] = pl.when(
            missing & outcome.is_in(LOOKUP_NOT_FILLED_CAUSES)
        ).then(outcome)
        # per label, the number of missing cells with it, e.g. "filled"
        label_count_exprs = [
            (missing & (outcome == label)).sum().alias(label)
            for label in (
                'filled',
                'filled using parent values',
                *LOOKUP_NOT_FILLED_CAUSES,
            )
        ]

        # --- Known values compared with the other rows of their group ---
        # a known value is compared when at least one other row of its
        # group holds a value, since the group's count includes the cell
        known_value_compared = pl.col(column).is_not_null() & (
            pl.col(f'__rows_with_value_{column}') >= 2
        )
        # a compared value agrees only when its group holds one value. A
        # group with several values cannot fill a cell, so none of its known
        # values count as evidence that the lookup's values are right, even
        # those that match each other, e.g. three "Lyon" next to one "Graz"
        known_value_agrees = known_value_compared & (distinct_values == 1)
        column_count_exprs.append(
            pl.struct(
                missing.sum().alias('missing'),
                *label_count_exprs,
                known_value_compared.sum().alias('known_compared'),
                known_value_agrees.sum().alias('known_agreeing'),
            ).alias(column)
        )
    # every column's counts in one pass, as one dict per column, e.g.
    # {"cost_basis": {"missing": 3, "filled": 0, ...}, "unit_price": {...}}
    counts = grouped_lf.select(column_count_exprs).collect().row(0, named=True)

    # --- One result per column ---
    column_results = []
    for column in target_columns:
        column_counts = counts[column]
        causes = {
            cause: column_counts[cause]
            for cause in LOOKUP_NOT_FILLED_CAUSES
            if column_counts[cause]
        }
        using_parent_values_count = column_counts['filled using parent values']
        column_result = {
            'column': column,
            'missing': column_counts['missing'],
            'filled': column_counts['filled'] + using_parent_values_count,
        }
        if using_parent_values_count:
            column_result['filled_using_parent_values'] = (
                using_parent_values_count
            )
        column_result['cells_not_filled_count'] = sum(causes.values())
        if causes:
            column_result['causes'] = causes
        column_result['known_compared'] = column_counts['known_compared']
        column_result['known_agreeing'] = column_counts['known_agreeing']
        # cells filled with a key or value a parent fills make the count an
        # upper bound, which the plan shows as "up to"
        if using_parent_values_count:
            column_result['estimated'] = True
        column_results.append(column_result)
    return column_results, is_filled_exprs, cause_exprs


def _write_target_lookup_summary(
    column_results: list[dict], key_columns: list[str], depends_on: list[str]
) -> str:
    """Write what check_target_lookup_step found, one line per target
    column.

    Args:
        column_results: The counts per target column, as
            _count_target_lookup_results returns them.
        key_columns: The target columns whose shared values make a group.
        depends_on: The step's parents, named where a count depends on
            their fills, e.g. ["step_1"], or [] without parents.

    Returns:
        The summary, e.g.
        "Looked up `unit_price` in other rows sharing the same
        `instrument_id` and `snapshot_date`.
        `unit_price`: 2 of 2 missing values would be filled. Known values:
        8 of 8 agree.", or for a count that depends on parents "... up to
        4 of 6 missing values would be filled; 2 depend on values that
        step_1 fills. ..."
    """
    target_columns_text = ', '.join(
        f'`{column_result["column"]}`' for column_result in column_results
    )
    # the key columns in backticks joined with commas and a final "and",
    # e.g. "`instrument_id` and `snapshot_date`"
    quoted_keys = [f'`{column}`' for column in key_columns]
    keys_text = ' and '.join(
        [', '.join(quoted_keys[:-1]), quoted_keys[-1]]
        if len(quoted_keys) > 1
        else quoted_keys
    )
    summary_lines = [
        f'Looked up {target_columns_text} in other rows sharing the same '
        f'{keys_text}.'
    ]
    for column_result in column_results:
        cause_text = ''.join(
            f' {count:,} left empty: {cause}.'
            for cause, count in column_result.get('causes', {}).items()
        )
        # one line per column, e.g. "`unit_price`: 2 of 2 missing values
        # would be filled. Known values: 8 of 8 agree.", with "up to 4 of 6
        # ...; 2 depend on values that step_1 fills" when parents fill some
        # keys or values
        summary_lines.append(
            f'`{column_result["column"]}`: '
            f'{_write_fill_count_text(column_result, depends_on)}.'
            f'{cause_text} '
            f'{_write_known_values_text(column_result, "lookup")}'
        )
    return '\n'.join(summary_lines)


def _build_target_lookup_example(
    grouped_row: dict,
    key_columns: list[str],
    target_columns: list[str],
    parent_steps: dict[str, list[str]],
) -> dict:
    """Build one example row of a target lookup step for the planner.

    Args:
        grouped_row: A row of the grouped frame, as _group_target_by_key
            returns it, e.g. {"instrument_id": "AAPL", "unit_price": None,
            "__values_unit_price": [203.2], ...}.
        key_columns: The target columns whose shared values make a group.
        target_columns: The target columns the step fills.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"department_id": ["step_1"]}, or {} without parents.

    Returns:
        The row's key and target values, and per target column the
        distinct values held by all rows of its key group, the row itself
        included, e.g. {"target": {"instrument_id": "AAPL",
        "snapshot_date": "2024-01-18", "unit_price": None},
        "key_group_values": {"unit_price": [203.2]}}. A cell a parent fills
        shows "<filled by step_1>" in target, and a value list that waits
        for a parent ["<filled once step_1 fills department_id>"].
    """
    # per column a parent fills, the text its cells show, e.g.
    # {"department_id": "<filled by step_1>"}
    parent_markers = {
        column: f'<filled by {" or ".join(step_ids)}>'
        for column, step_ids in parent_steps.items()
    }
    # the row's values of all key columns and all target columns the step
    # fills, leaving out the target's other columns, or the parent's
    # marker where a parent fills the cell
    target_values = {
        column: (
            parent_markers[column]
            if grouped_row[f'__parent_filled_{column}']
            else grouped_row[column]
        )
        for column in [*key_columns, *target_columns]
    }
    # the key parts a parent fills, e.g. "step_1 fills department_id", for
    # a row whose key comes from a parent
    key_from_parents_text = ' and '.join(
        f'{" or ".join(parent_steps[column])} fills {column}'
        for column in key_columns
        if grouped_row[f'__parent_filled_{column}']
    )
    # per target column what the lookup can copy from, always a list
    key_group_values = {}
    for column in target_columns:
        # the key comes from a parent, so which group it joins is not known
        if grouped_row['__key_filled_by_parent']:
            key_group_values[column] = [
                f'<filled once {key_from_parents_text}>'
            ]
        # the key has no value of its own, but a parent fills one in another
        # row with the same key
        elif (
            not grouped_row[f'__values_{column}']
            and grouped_row[f'__any_value_for_key_filled_by_parent_{column}']
        ):
            key_group_values[column] = [
                f'<filled once {" or ".join(parent_steps[column])} fills '
                f'{column}>'
            ]
        # the group's distinct values, where "or []" turns the null list of
        # a row with an empty key into an empty list
        else:
            key_group_values[column] = grouped_row[f'__values_{column}'] or []
    return {'target': target_values, 'key_group_values': key_group_values}


def _pick_target_lookup_examples(
    grouped_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    parent_steps: dict[str, list[str]],
    cause_exprs: dict[str, pl.Expr],
) -> tuple[list[dict], list[dict], list[dict]]:
    """Pick example rows of a target lookup step for the planner.

    Args:
        grouped_lf: The target rows with the values of their key group, as
            _group_target_by_key returns them.
        target_columns: The target columns the step fills.
        key_columns: The target columns whose shared values make a group.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"department_id": ["step_1"]}, or {} without parents.
        cause_exprs: Per target column the expression that gives the cause
            of each missing cell the lookup leaves empty, null elsewhere, as
            _count_target_lookup_results returns it.

    Returns:
        Rows the lookup would fill, those it fills from values in the data
        first, then those that wait for a parent's key or value, and rows
        whose known values were compared with the other rows of their
        group, each as _build_target_lookup_example builds it. And rows the
        lookup leaves empty, built the same way with the cause per target
        column after the values.
    """
    # the columns each picked row is read with, the key and target columns,
    # each target column's list of the group's distinct values, and the
    # flags for what the parents fill
    example_columns = (
        key_columns
        + target_columns
        + [f'__values_{column}' for column in target_columns]
        + [
            f'__parent_filled_{column}'
            for column in [*key_columns, *target_columns]
        ]
        + ['__key_filled_by_parent']
        + [
            f'__any_value_for_key_filled_by_parent_{column}'
            for column in target_columns
        ]
    )

    # --- Rows the lookup would fill ---
    # a row the lookup fills has at least one target column that is empty,
    # not filled by a parent, while its key group holds exactly one value
    row_gets_a_value = pl.any_horizontal(
        [
            pl.col(column).is_null()
            & ~pl.col(f'__parent_filled_{column}')
            & pl.col(f'__fill_{column}').is_not_null()
            for column in target_columns
        ]
    )
    fillable_rows_lf = grouped_lf.filter(row_gets_a_value)
    # a row the lookup fills once a parent fills its key, or a value for its
    # key, in at least one empty target column
    row_waits_for_parent = pl.any_horizontal(
        [
            pl.col(column).is_null()
            # a cell a parent fills itself is the parent's work, not this
            # step's, so it is never shown in this step's filled examples
            & ~pl.col(f'__parent_filled_{column}')
            & (
                pl.col('__key_filled_by_parent')
                | (
                    (pl.col(f'__distinct_values_{column}') == 0)
                    & pl.col(f'__any_value_for_key_filled_by_parent_{column}')
                )
            )
            for column in target_columns
        ]
    )
    waiting_rows_lf = grouped_lf.filter(row_waits_for_parent)

    # --- Rows with a known value to compare ---
    known_value_comparable_exprs = []
    known_value_disagrees_exprs = []
    for column in target_columns:
        # True per row where the row holds a value and at least one other
        # row of its group does too, so the two can be compared
        known_value_comparable = pl.col(column).is_not_null() & (
            pl.col(f'__rows_with_value_{column}') >= 2
        )
        known_value_comparable_exprs.append(known_value_comparable)
        # True per comparable row whose group holds more than one value
        known_value_disagrees_exprs.append(
            known_value_comparable & (pl.col(f'__distinct_values_{column}') > 1)
        )
    # a row qualifies when any of its target columns qualifies
    disagreeing_rows_lf = grouped_lf.filter(
        pl.any_horizontal(known_value_disagrees_exprs)
    )
    # comparable rows without any disagreeing value, so no row is in both
    agreeing_rows_lf = grouped_lf.filter(
        pl.any_horizontal(known_value_comparable_exprs)
        & ~pl.any_horizontal(known_value_disagrees_exprs)
    )

    # --- Picking, one row per key group when there are enough groups ---
    picked_rows = []
    for rows_lf in (fillable_rows_lf, disagreeing_rows_lf, agreeing_rows_lf):
        # subset compares rows only on the key and target columns, the ones
        # an example shows, so the examples never show the same row twice;
        # only the first of equal rows is kept
        rows_lf = rows_lf.unique(
            subset=[*key_columns, *target_columns],
            keep='first',
            maintain_order=True,
        )
        # the first row of each key group in file order, so five examples
        # show five different groups when at least five have rows
        one_row_per_group_lf = rows_lf.unique(
            subset=key_columns, keep='first', maintain_order=True
        )
        group_count = one_row_per_group_lf.select(pl.len()).collect().item()
        if group_count >= CHECK_EXAMPLE_ROW_COUNT:
            rows_lf = one_row_per_group_lf
        picked_rows.append(
            _pick_random_rows(rows_lf, CHECK_EXAMPLE_ROW_COUNT, example_columns)
        )
    filled_rows, disagreeing_rows, agreeing_rows = picked_rows
    # rows filled from values in the data show real values, so they come
    # first; rows that wait for a parent only fill up the five, which still
    # beats showing no example at all
    if len(filled_rows) < CHECK_EXAMPLE_ROW_COUNT:
        filled_rows += _pick_random_rows(
            # rows that repeat the key and target columns look the same
            waiting_rows_lf.unique(
                subset=[*key_columns, *target_columns],
                keep='first',
                maintain_order=True,
            ),
            CHECK_EXAMPLE_ROW_COUNT - len(filled_rows),
            example_columns,
        )
    # up to three disagreeing rows first, so a failed column shows its
    # evidence, then agreeing ones, so a passing step shows what carried it
    known_rows = (
        disagreeing_rows[:MAX_DISAGREEING_EXAMPLE_ROWS] + agreeing_rows
    )[:CHECK_EXAMPLE_ROW_COUNT]

    filled_examples = [
        _build_target_lookup_example(
            row, key_columns, target_columns, parent_steps
        )
        for row in filled_rows
    ]
    known_examples = [
        _build_target_lookup_example(
            row, key_columns, target_columns, parent_steps
        )
        for row in known_rows
    ]

    # --- Rows the lookup leaves empty ---
    # the grouped rows with one column per target column that holds the
    # cause where the lookup leaves the cell empty, e.g. "__cause_cost_basis"
    # holds "no other row with the same key has a value", and null elsewhere
    rows_with_causes_lf = grouped_lf.with_columns(
        cause_expr.alias(f'__cause_{column}')
        for column, cause_expr in cause_exprs.items()
    )
    still_missing_rows = _pick_still_missing_rows(
        rows_with_causes_lf=rows_with_causes_lf,
        target_columns=target_columns,
        example_target_columns=[*key_columns, *target_columns],
        key_columns=key_columns,
        example_builder_columns=example_columns,
        causes=LOOKUP_NOT_FILLED_CAUSES,
    )
    still_missing_examples = []
    for row in still_missing_rows:
        # the row's target values and its key group's values, as the other
        # examples show them
        example = _build_target_lookup_example(
            grouped_row=row,
            key_columns=key_columns,
            target_columns=target_columns,
            parent_steps=parent_steps,
        )
        # this row's causes, read from its __cause_<column> columns and
        # added to this row's example by target column name, e.g. {"target":
        # {"cost_basis": null}, ..., "cause": {"cost_basis": "no other ..."}}
        example['cause'] = _read_row_causes(
            row=row, target_columns=target_columns
        )
        still_missing_examples.append(example)
    return filled_examples, known_examples, still_missing_examples


@tool
def check_target_lookup_step(
    step_id: str,
    depends_on: list[str],
    target_columns: list[str],
    key_columns: list[str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    plan_context: Annotated[Optional[dict], InjectedToolArg] = None,
) -> str:
    """Tests a target_lookup step you are considering, on the full data.
    Use the result to decide whether the step goes into your plan, and to
    see which missing values remain after it. It reads the full target
    dataset.

    A lookup fills a missing cell by copying the value from the other
    target rows that share the same key. It copies only when all of those
    rows hold one and the same value. For each target column the check
    counts how many missing values the lookup would fill and names the
    cause for each one it leaves empty. It also tests the known values. A
    known value is a cell in a target column that already holds a value,
    and it agrees when the other rows with its key hold exactly that value
    too.

    You must call it for every target_lookup step, with the step's columns
    and key as you would write them in the plan. Only a step whose result
    is passed goes into your plan. A step passes only when it fills at least
    one missing value and its known values agree. Agreeing known values
    alone are not enough, since the rows that share a missing cell's key
    can all be empty too, and then the lookup has nothing to copy.
    The summary says what the check found, and the action says what to do
    next.

    Args:
        step_id: The step's id as you write it in the plan, e.g. "step_2".
        depends_on: The ids of the steps this step waits for, as you write
            them in the plan, e.g. ["step_1"], or [] when it waits for none.
        target_columns: The target columns the step fills, e.g.
            ["manager_name"], or several that share the same key, e.g.
            ["department_name", "manager_name"].
        key_columns: The target columns whose shared values determine that
            rows hold the same value in target_columns, e.g.
            ["department_id"], or several for a combined key, e.g.
            ["department_id", "location"].

    Returns:
        JSON with
        - result: "passed" when the step can go into your plan unchanged,
          "failed" when it cannot.
        - estimated_confidence: for a passed result only. How likely the
          values the step fills are right, from 0.0 to 1.0. The more known
          values were compared, the higher it can get. 7 of 7 agreeing give
          0.64, and 100 of 100 give 0.96. So a low value with few known
          values is fine, and a low value with many known values, some
          disagreeing with what this step would fill in, means you should
          check whether the step can be improved.
        - summary: what the check found, one line per target column.
        - action: what to do next.
        - columns: for each target column, what the lookup would fill,
          what it leaves empty and why, and its known values.
          known_compared is the number of known values whose key has at
          least one other row with a value, and known_agreeing how many of
          those the other rows agree with, e.g. {"column": "manager_name",
          "missing": 84, "filled": 71, "cells_not_filled_count": 13,
          "causes": {"no other row with the same key has a value": 9,
          "other rows with the same key disagree": 4}, "known_compared":
          316, "known_agreeing": 316}.
          If you list steps in depends_on, missing excludes the cells those
          parent steps fill. filled_using_parent_values holds the count of
          missing values this step can fill only after the parent steps
          have filled their values. When it is above 0, estimated is true,
          since the check counts these cells before the parent's values
          exist and this count holds only if the parent delivers them.
        - example_filled_rows: up to 5 rows the lookup would fill, for
          missing values with different keys where possible.
        - example_known_rows: up to 5 rows that hold a value and whose key
          has at least one other row with a value.
        - example_still_missing_rows: up to 5 rows the lookup leaves empty,
          with at least one row for each cause this check found, e.g.
          {"target": {"department_id": "D31", "manager_name": null},
          "key_group_values": {"manager_name": []}, "cause":
          {"manager_name": "no other row with the same key has a value"}}.
        - passing_checks_so_far: the steps that passed their checks so far,
          this one included when it passed, one entry per step, e.g.
          {"step_id": "step_1", "strategy": "target_lookup", "depends_on":
          [], "target_columns": ["city"], "key_columns": ["office_id"],
          "filled": 12, "missing": 14, "estimated_confidence": 0.71}. When
          you change a step that passed and it passes again, the steps
          that depend on it leave this list until you check them again.
        - still_missing: per column the dataset's missing values minus
          those the steps in passing_checks_so_far fill, this one included
          when it passed, e.g. {"city": 2, "phone": 9, "country": 14}, or
          {} when none are left. A column's count is an estimate when any
          listed step filling it is estimated.
        Each example row shows only the key columns and target_columns,
        and per target column the distinct values that all rows with its
        key hold. In this row from example_filled_rows, the empty
        "manager_name" would get "Mara Lind": {"target": {"department_id":
        "D12", "manager_name": null}, "key_group_values": {"manager_name":
        ["Mara Lind"]}}. A cell a parent step fills shows "<filled by
        step_1>" in target, and a value list that waits for a parent
        ["<filled once step_1 fills department_id>"].
        Returns one sentence naming the problem instead when a column does
        not exist, a list is empty, or a column is in both lists.
    """
    # --- Validate the arguments ---
    args_error = _validate_check_target_lookup_step_args(
        target_lf, target_columns, key_columns
    )
    if args_error:
        return args_error

    # --- Read what the parent steps fill ---
    # a sentence when a parent has no passing check, else per column the
    # ids of the rows the parents fill, e.g. {"department_id": Series([3])},
    # and the parent step_ids that fill it, e.g. {"department_id":
    # ["step_1"]}, and the columns whose parent fills are estimated
    parent_error, parent_fills, parent_steps, estimated_columns = (
        _read_parent_fills(plan_context, step_id, depends_on)
    )
    if parent_error:
        return parent_error
    # the target with a boolean helper column __parent_filled_<column> per
    # key and target column, True in the rows where a parent step fills
    # that column and False otherwise
    parent_filled_lf = _mark_parent_fills(
        target_lf, parent_fills, [*key_columns, *target_columns]
    )

    # --- Group the target by key and judge the step ---
    grouped_lf = _group_target_by_key(
        parent_filled_lf, target_columns, key_columns
    )
    # count per column what the lookup fills and leaves empty, decide
    # whether the step passes and what the planner does next, and pick
    # example rows
    column_results, is_filled_exprs, cause_exprs = _count_target_lookup_results(
        grouped_lf, target_columns
    )
    # adds "estimated": True to the counts dict of each column whose count
    # rests on a parent's estimated fills, in the column or a key column;
    # the planner agent gets the flag in `columns`, the record below too
    _mark_estimated_columns(
        column_results,
        estimated_columns,
        input_columns={column: key_columns for column in target_columns},
    )
    result, action = _judge_step_check(
        column_results=column_results,
        strategy='target_lookup',
        key_columns=key_columns,
        parent_steps=parent_steps,
    )
    filled_examples, known_examples, still_missing_examples = (
        _pick_target_lookup_examples(
            grouped_lf=grouped_lf,
            target_columns=target_columns,
            key_columns=key_columns,
            parent_steps=parent_steps,
            cause_exprs=cause_exprs,
        )
    )

    # --- Build the reply and record the check ---
    check_output: dict[str, Any] = {'result': result}
    # the confidence the plan enrichment sets for the step, shown to the
    # planner only for a passed result, since a failed step cannot be planned
    if result == 'passed':
        check_output['estimated_confidence'] = compute_check_confidence(
            column_results, use_rare_match_rule=False
        )
    # one line on the lookup and one per column with its counts, the text
    # the planner reads to understand the result
    check_output['summary'] = _write_target_lookup_summary(
        column_results, key_columns, depends_on
    )
    check_output['action'] = action
    check_output['columns'] = column_results
    check_output['example_filled_rows'] = filled_examples
    check_output['example_known_rows'] = known_examples
    check_output['example_still_missing_rows'] = still_missing_examples
    # record the call with its step id, parents, args, result and filled row
    # ids, so the plan validators can match the planned step to it and the
    # checks of later steps know which cells it fills
    _record_check_result(
        plan_context,
        tool_name='check_target_lookup_step',
        step_id=step_id,
        depends_on=depends_on,
        strategy='target_lookup',
        args={'target_columns': target_columns, 'key_columns': key_columns},
        check_output=check_output,
        # the target rows with the value the lookup would fill per column in
        # __fill_<column>, which the fill filters below run on
        rows_lf=grouped_lf,
        # per target column, the condition the counts above used for the
        # cells this step fills, without the cells parent steps fill, so the
        # record holds exactly those
        is_filled_exprs=is_filled_exprs,
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)


def _validate_check_web_lookup_step_args(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    request_template: str,
    extract_instructions: dict[str, str],
    rows_covered: dict[str, list[Any]],
) -> Optional[str]:
    """Validate the arguments of a check_web_lookup_step call against the
    data.

    Args:
        target_lf: The target dataset.
        target_columns: The target columns the step fills.
        key_columns: The target columns whose values find each row in the
            web source.
        request_template: The search query or URL with key column names in
            braces, e.g. "https://airports.example.com/{iata_code}".
        extract_instructions: One instruction per target column, e.g.
            {"elevation_m": "Elevation in meters, e.g. 114"}.
        rows_covered: The filter column values a row must have to be looked
            up, e.g. {"country": ["Portugal", "Spain"]}; empty for every
            row.

    Returns:
        One sentence naming the problem, e.g. "'Portugl' is not a value of
        the filter column 'country'.", or None when the arguments fit the
        data.
    """
    if not target_columns or not key_columns:
        return 'target_columns and key_columns need at least one column.'
    target_names = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    for name in [*target_columns, *key_columns, *rows_covered]:
        if name not in target_names:
            return (
                f'Unknown target column {name!r}. The target has the columns '
                f'{target_names}.'
            )
    for name in target_columns:
        if name in key_columns:
            return (
                f'{name!r} is in both target_columns and key_columns. A web '
                'lookup finds each row by its key, so the key cannot be one '
                'of the columns it fills.'
            )
    if set(extract_instructions) != set(target_columns):
        return (
            'extract_instructions needs one instruction per target column, '
            f'for {target_columns}, and has them for '
            f'{list(extract_instructions)}.'
        )
    # the same template check the step's fetch runs, so the check and the
    # step accept the same templates
    try:
        _check_request_template(request_template, key_columns)
    except ValueError as exc:
        return f'{exc}.'

    # the filter picks which rows the source can answer, so it uses columns
    # that neither find the row nor get filled, and names values the data has
    for name, values in rows_covered.items():
        if name in key_columns or name in target_columns:
            return (
                f'The filter column {name!r} you gave in rows_covered is a '
                'key or target column of this step. Filter the rows by a '
                'column that is neither.'
            )
        if not values:
            return (
                f'The filter column {name!r} you gave in rows_covered lists '
                'no values. Give the values a row must have to be looked up.'
            )
        try:
            present_values = (
                target_lf.filter(pl.col(name).is_in(values))
                .select(pl.col(name).unique())
                .collect()
                .to_series()
                .to_list()
            )
        except pl.exceptions.PolarsError:
            return (
                f'The values of the filter column {name!r} do not match its '
                'type. Give them as the column holds them.'
            )
        for value in values:
            if value not in present_values:
                return (
                    f'{value!r} is not a value of the filter column {name!r}.'
                )

    # a filter that keeps no missing value leaves the step nothing to fill
    filter_exprs = [
        pl.col(name).is_in(values) for name, values in rows_covered.items()
    ]
    missing_in_filter_count = (
        target_lf.filter(
            pl.any_horizontal(pl.col(target_columns).is_null()),
            *filter_exprs,
        )
        .select(pl.len())
        .collect()
        .item()
    )
    if missing_in_filter_count == 0:
        return (
            f'No row matching rows_covered misses a value in {target_columns}, '
            'so this step has nothing to fill.'
        )
    return None


def _build_row_is_looked_up_check(
    key_columns: list[str], rows_covered: dict[str, list[Any]]
) -> pl.Expr:
    """Build the expression that is True in a row a web lookup step looks
    up, one whose key columns all hold a value and whose filter columns
    each hold one of their listed values.

    Args:
        key_columns: The key columns, e.g. ["iata_code"].
        rows_covered: The filter column values a row must have, e.g.
            {"country": ["Portugal", "Spain"]}, or {} for every row. The
            planner may leave it out, i.e. None, which the tool turns into
            {} before calling this.

    Returns:
        The expression, e.g. for the arguments above True for a Portuguese
        airport with an IATA code.
    """
    # the key values fill the request, so only a row whose key columns all
    # hold a value can be looked up
    row_is_looked_up = pl.all_horizontal(pl.col(key_columns).is_not_null())
    # the web lookup filter, rows_covered, keeps only the rows with a listed
    # value in every filter column; with {} it keeps every row
    for name, values in rows_covered.items():
        row_is_looked_up = row_is_looked_up & pl.col(name).is_in(values)
    return row_is_looked_up


def _build_key_filled_by_parent_check(key_columns: list[str]) -> pl.Expr:
    """Build the expression that is True in a row whose key is empty now
    and complete once its parent steps have run.

    Args:
        key_columns: The key columns, e.g. ["provider", "model_slug"].

    Returns:
        The expression, True where at least one key column is empty and
        every key column holds a value or is filled by a parent, read from
        the "__parent_filled_<column>" flags of `_mark_parent_fills`.
    """
    # the key is empty now, at least one key column has no value
    key_empty_now = pl.any_horizontal(
        pl.col(column).is_null() for column in key_columns
    )
    # the key is complete once the parents have run. Each key column has a
    # value then if it has one now or a parent fills it, so "or" per column,
    # and every key column needs one, so all_horizontal across them
    key_complete_after_parents = pl.all_horizontal(
        pl.col(column).is_not_null() | pl.col(f'__parent_filled_{column}')
        for column in key_columns
    )
    return key_empty_now & key_complete_after_parents


def _group_target_by_web_key(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    rows_covered: dict[str, list[Any]],
) -> pl.DataFrame:
    """Group the rows a web lookup step would look up by their key.

    Gives one row per key, with per target column how many missing cells
    the key's rows have, which rows those are, and the known value they
    hold. The step sends one request per key, so a key found fills all
    its missing cells, and its known value is what the web's value gets
    compared with. A cell a parent step fills is not missing. A target
    row whose key is empty now and filled by a parent step counts as a
    key of its own, since the step looks it up once the parent has run.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per key and target column, from `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["elevation_m"].
        key_columns: The target columns whose values find each row in the
            web source, e.g. ["iata_code"].
        rows_covered: The filter column values a row must have to be looked
            up, e.g. {"country": ["Portugal", "Spain"]}; empty for every
            row.

    Returns:
        One row per distinct key of the rows to look up, plus one row per
        target row whose key a parent fills, with "__key_filled_by_parent"
        True. Per target column the key's missing cell count, the row ids
        of those cells and its known value, null when the key's rows hold
        none or several different ones, and always null for a key a parent
        fills. Example, where a parent fills the key of target row 3:
            iata_code | __key_filled_by_parent | __missing_count_elevation_m
            LIS       | false                  | 2
            OPO       | false                  | 0
            null      | true                   | 1
            ... and __missing_ids_elevation_m [0, 1], [], [3],
            __known_elevation_m null, 69, null
    """
    # --- The rows to look up ---
    # a row whose key is empty now and complete once its parents have run.
    # At least one key column is empty, and every key column holds a value
    # or is filled by a parent
    key_filled_by_parent = _build_key_filled_by_parent_check(key_columns)
    # the filter rows_covered applies to these rows as to any other
    for name, values in rows_covered.items():
        key_filled_by_parent = key_filled_by_parent & pl.col(name).is_in(values)
    to_look_up_lf = target_lf.filter(
        _build_row_is_looked_up_check(key_columns, rows_covered)
        | key_filled_by_parent
    )

    # --- One group per key ---
    # The rows whose key a parent fills all hold an empty key now, so
    # grouping by the key columns alone would merge them into one key. Each
    # gets its own key value at run time, so each is grouped on its own row
    # id instead, a group of one row. This counts one key per such row,
    # which is an upper bound; two of them may turn out to hold the same
    # key value, and then fetch sends one request for both
    grouping_key = pl.when(key_filled_by_parent).then(pl.col('solantis_idx'))
    grouped_lf = to_look_up_lf.with_columns(
        grouping_key.alias('__parent_key_row_id')
    )

    # per target column, the key's missing count, the ids of those cells
    # and its known value, each aggregated over the key's rows below
    per_key_exprs = []
    for column in target_columns:
        # a cell a parent fills is the parent's to fill, not this step's
        missing = pl.col(column).is_null() & ~pl.col(
            f'__parent_filled_{column}'
        )
        known_values = pl.col(column).drop_nulls()
        per_key_exprs += [
            missing.sum().alias(f'__missing_count_{column}'),
            # which rows the key fills, for the check's record of the cells
            # it counts as filled
            pl.col('solantis_idx')
            .filter(missing)
            .alias(f'__missing_ids_{column}'),
            # a key whose rows hold different known values has no one value
            # to compare with, so it compares none, as the lookup does. A
            # key a parent fills cannot be looked up yet, so it has none
            pl.when(
                (known_values.n_unique() == 1)
                & pl.col('__parent_key_row_id').first().is_null()
            )
            .then(known_values.first())
            .alias(f'__known_{column}'),
        ]
    return (
        grouped_lf.group_by(
            [*key_columns, '__parent_key_row_id'], maintain_order=True
        )
        .agg(per_key_exprs)
        # the row id did its work in the grouping, and the flag says which
        # keys a parent fills
        .with_columns(
            pl.col('__parent_key_row_id')
            .is_not_null()
            .alias('__key_filled_by_parent')
        )
        .drop('__parent_key_row_id')
        .collect()
    )


def _count_web_requests(
    keys_df: pl.DataFrame,
    target_columns: list[str],
    request_template: str,
) -> int:
    """Count the requests a web lookup step sends.

    Fetch sends each distinct request once, so keys that fill the request
    the same way share it, e.g. "https://airports.example.com/countries/
    {country}" sends one request per country, not one per airport.

    Args:
        keys_df: The rows to look up grouped by key, from
            `_group_target_by_web_key`.
        target_columns: The target columns the step fills, e.g.
            ["elevation_m"].
        request_template: The search query or URL with key column names in
            braces, e.g. "{iata_code} airport elevation".

    Returns:
        The number of distinct requests for the keys with a missing value,
        e.g. 12 when 120 airports lie in 12 countries. Each key a parent
        fills adds one request, since its value is not known yet.
    """
    # the keys with a missing cell in a target column, the ones fetch
    # looks up
    missing_keys_df = keys_df.filter(
        pl.any_horizontal(
            pl.col(f'__missing_count_{column}') > 0 for column in target_columns
        )
    )
    if missing_keys_df.height == 0:
        return 0
    # the columns the template names in braces, e.g. ["country"]
    placeholder_columns = list(
        dict.fromkeys(
            placeholder
            for _, placeholder, _, _ in string.Formatter().parse(
                request_template
            )
            if placeholder
        )
    )
    # a request without columns in braces is the same for every key, so one
    # request serves all rows the step looks up, those in rows_covered or
    # every row when it has none
    if not placeholder_columns:
        return 1
    # each distinct combination of those columns' values fills one request.
    # A key a parent fills has no value yet, so it counts as one request of
    # its own; two such keys may share a value at run time, so this is the
    # most requests the step can send
    is_parent_key = pl.col('__key_filled_by_parent')
    existing_request_count = (
        missing_keys_df.filter(~is_parent_key)
        .select(placeholder_columns)
        .n_unique()
    )
    parent_key_count = missing_keys_df.filter(is_parent_key).height
    return existing_request_count + parent_key_count


def _write_web_lookup_notes(
    column_results: list[dict[str, Any]],
    request_template: str,
    request_count: int,
    cost_usd: float,
) -> str:
    """Write the notes a passed web lookup step adds to its action.

    Args:
        column_results: The counts per target column, as
            `_count_web_lookup_results` returns them.
        request_template: The search query or URL with key column names in
            braces, e.g. "{model_slug} context window".
        request_count: The requests the step sends, from
            `_count_web_requests`.
        cost_usd: What the step would cost in dollars, e.g. 1.44.

    Returns:
        The notes separated by blank lines, one per reason why columns are
        unverified and one when the step sends many requests or costs a
        lot, or "" when none applies, e.g. "`max_output_tokens` could not be
        verified, because ..."
    """
    notes = []
    # a column whose found values were never compared with a known value
    # passes unverified, so the planner checks the values by common sense;
    # the columns are grouped by why, so each reason is one note
    no_known_value_found_columns, no_known_values_in_target_columns = [], []
    for column_result in column_results:
        # at least one known value was compared with a web value, so the
        # column is verified and needs no note
        if column_result['known_compared']:
            continue
        # known keys were looked up with their values hidden, but the web
        # gave none of them a value
        if column_result['known_values_tested']:
            no_known_value_found_columns.append(column_result['column'])
        # the target has no known value in this column in the rows this
        # step looks up, so there was nothing to test
        else:
            no_known_values_in_target_columns.append(column_result['column'])
    # per reason its columns, why they are unverified, and the detail that
    # leads to it
    unverified_groups = [
        (
            no_known_value_found_columns,
            'this web lookup found none of their known values',
            'The check looked up keys with a known value, hiding that value, '
            'and the web gave none of them back. ',
        ),
        (
            no_known_values_in_target_columns,
            'no row this step looks up holds a known value in them',
            '',
        ),
    ]
    for columns, reason_text, detail_text in unverified_groups:
        if not columns:
            continue
        # the columns in backticks joined with commas and a final "and",
        # e.g. "`context_window_tokens` and `max_output_tokens`"
        quoted_columns = [f'`{column}`' for column in columns]
        columns_text = ' and '.join(
            [', '.join(quoted_columns[:-1]), quoted_columns[-1]]
            if len(quoted_columns) > 1
            else quoted_columns
        )
        intro_paragraph = (
            f'{columns_text} could not be verified, because {reason_text}.'
        )
        detail_paragraph = (
            f'{detail_text}So the check could not test whether the values '
            'this step finds are correct.'
        )
        action_paragraph = (
            'Read `example_filled_rows` before planning the step. Check that '
            'each value fits its row, with the same unit and range as the '
            f'known values of {columns_text} elsewhere in the target, and '
            'that it is a plausible value for its key. Plan the step only if '
            'you are confident the values it finds are correct.'
        )
        notes.append(
            '\n\n'.join([intro_paragraph, detail_paragraph, action_paragraph])
        )

    # many requests or a high cost, so the planner tries a cheaper way to
    # fill the same values first
    is_costly = cost_usd > WEB_STEP_COST_NUDGE_USD
    if request_count > REQUEST_NUDGE_COUNT or is_costly:
        # the columns the request names in braces, e.g. "`model_slug`"
        placeholder_columns = dict.fromkeys(
            placeholder
            for _, placeholder, _, _ in string.Formatter().parse(
                request_template
            )
            if placeholder
        )
        request_columns_text = ' and '.join(
            f'`{column}`' for column in placeholder_columns
        )
        too_much_text = (
            ', which is usually too much for one step' if is_costly else ''
        )
        notes.append(
            f'This step sends {request_count:,} requests, one per '
            f'{request_columns_text}, and would cost about ${cost_usd:.2f}'
            f'{too_much_text}. Each request is a web search or a page '
            'download and an LLM request to read its pages, so many requests '
            'make the step slow and expensive to run. Try a cheaper way to '
            'fill the missing values first. One page or source file that '
            'lists all these values needs only one request. When no single '
            'page lists them all, a page per group often does, where a group '
            'is the rows that share a value in one column. When these pages '
            'share one URL pattern, add that column to `key_columns` and to '
            'the URL, so the step sends one request per group. When they are '
            'on different sites, plan one step per site, each with '
            '`rows_covered` set to its group. Plan the step as it is only '
            'when you have checked these ways and verified that none works.'
        )
    return '\n\n'.join(notes)


def _pick_web_test_keys(
    keys_df: pl.DataFrame,
    target_columns: list[str],
    request_template: str,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Pick the missing keys and known keys a web lookup check tests.

    Args:
        keys_df: The rows to look up grouped by key, from
            `_group_target_by_web_key`. Collected once, since the picks and
            the counts all read it.
        target_columns: The target columns the step fills, e.g.
            ["elevation_m"].
        request_template: The search query or URL with key column names in
            braces, e.g. "https://airports.example.com/{iata_code}".

    Returns:
        Two frames with the columns of `keys_df`:
        - missing_keys_df: random keys that exist in the target now and
          have a missing cell in at least one target column. Never a key a
          parent fills, since it has no value yet to put in a request.
        - known_keys_df: random keys with a known value in at least one
          target column.
        Per target column up to FIXED_PAGE_KEY_COUNT keys of each kind for
        a request without braces, which all keys share, else up to
        WEB_SAMPLE_KEY_COUNT.
    """
    # how many keys of each kind to test per column. A shared request tests
    # up to 50 missing and 50 known keys for one request, and a request per
    # key tests 8 missing and 8 known keys, 16 requests for one column
    test_key_count = (
        FIXED_PAGE_KEY_COUNT
        if _sends_one_request(request_template)
        else WEB_SAMPLE_KEY_COUNT
    )
    # the keys numbered, so a key picked for one column is not picked again
    numbered_keys_df = keys_df.with_row_index('__key_number')
    picked_numbers: dict[str, list[int]] = {
        'missing_with_existing_key': [],
        'known': [],
    }
    # every column gets its own test keys, since a column few keys miss
    # would otherwise often get none. A key picked for an earlier column
    # counts here too, so columns empty in the same rows share their keys
    for column in target_columns:
        has_missing_cell = pl.col(f'__missing_count_{column}') > 0
        # __missing_count_ leaves out cells a parent fills, and keys_df holds
        # only rows the step looks up, so 0 everywhere means the step fills
        # nothing in this column
        if numbered_keys_df.filter(has_missing_cell).height == 0:
            continue
        kind_conditions = {
            # keys_df holds the keys that exist now and the keys a parent
            # fills. A key a parent fills has no value yet to put in a
            # request, so it cannot be tested and is filtered out here
            'missing_with_existing_key': has_missing_cell
            & ~pl.col('__key_filled_by_parent'),
            'known': pl.col(f'__known_{column}').is_not_null(),
        }
        for kind, condition in kind_conditions.items():
            # True for a key already picked as this kind for an earlier
            # column, matched by its number in picked_numbers
            is_picked = pl.col('__key_number').is_in(picked_numbers[kind])
            candidates_df = numbered_keys_df.filter(condition)
            already_picked_count = candidates_df.filter(is_picked).height
            unpicked_df = candidates_df.filter(~is_picked)
            new_key_count = min(
                max(test_key_count - already_picked_count, 0),
                unpicked_df.height,
            )
            picked_numbers[kind] += unpicked_df.sample(new_key_count)[
                '__key_number'
            ].to_list()
    missing_keys_df, known_keys_df = (
        numbered_keys_df.filter(
            pl.col('__key_number').is_in(picked_numbers[kind])
        ).drop('__key_number')
        for kind in ('missing_with_existing_key', 'known')
    )
    return missing_keys_df, known_keys_df


def _extract_test_key_values(
    fetched_lf: pl.LazyFrame,
    test_keys_df: pl.DataFrame,
    key_columns: list[str],
    extract_instructions: dict[str, str],
) -> pl.LazyFrame:
    """Read the values of some test keys out of their fetched pages.

    Args:
        fetched_lf: The output of `fetch` for all test keys, one row per
            key with the key columns, the filled `request` and `pages`, the
            url, text and has_page_text of each page it returned. Example:
                model_slug      | request                  | pages
                claude-opus-5-5 | https://docs.anthropic.. | [{url, text,
                                                           |   has_page_text}]
        test_keys_df: The missing test keys or the known test keys from
            `_pick_web_test_keys`.
        key_columns: The key columns, e.g. ["model_slug"].
        extract_instructions: One instruction per target column, e.g.
            {"context_window_tokens": "Context window in tokens, e.g.
            200000"}.

    Returns:
        One row per test key with its key columns, `__page_returned`, and
        per target column the found value (a string) and its URL, null
        when not found. Example:
            model_slug      | __page_returned | context_window_tokens
            claude-opus-5-5 | true            | 200000
            ... and context_window_tokens_url | https://docs.anthropic...
    """
    # the fetched rows of these test keys only; a semi join keeps the rows
    # whose key is among them and adds no columns
    test_fetched_df = fetched_lf.join(
        test_keys_df.lazy().select(key_columns), on=key_columns, how='semi'
    ).collect()
    # the test keys' requests in batches of up to 8, one call of extract
    # each, since one call reads at most 12 pages and skips the rest. A page
    # all keys share is one request, so one batch
    requests = test_fetched_df['request'].unique(maintain_order=True)
    found_dfs = []
    # at least one call, so no test keys still give extract's empty frame
    for start in range(0, max(requests.len(), 1), WEB_SAMPLE_KEY_COUNT):
        batch_requests = requests.slice(start, WEB_SAMPLE_KEY_COUNT).to_list()
        batch_fetched_lf = test_fetched_df.lazy().filter(
            pl.col('request').is_in(batch_requests)
        )
        # one row per key with the found value and its URL per target column
        found_dfs.append(
            extract(batch_fetched_lf, extract_instructions).collect()
        )
    found_lf = pl.concat(found_dfs).lazy()
    # every test key with whether any page came back for it, to tell "no web
    # page returned" from "value not found in web source"
    page_returned_lf = test_fetched_df.lazy().select(
        *key_columns,
        (pl.col('pages').list.len() > 0).alias('__page_returned'),
    )
    return page_returned_lf.join(found_lf, on=key_columns, how='left')


def _look_up_web_test_keys(
    missing_keys_df: pl.DataFrame,
    known_keys_df: pl.DataFrame,
    key_columns: list[str],
    target_columns: list[str],
    source_type: SourceType,
    request_template: str,
    extract_instructions: dict[str, str],
) -> tuple[pl.LazyFrame, pl.LazyFrame]:
    """Look up the test keys on the web, the way the step would.

    Fetches once for the missing and known test keys together, so a page
    all keys share opens once and a key of both kinds gets one request.
    Then reads the values in one extract call per kind, which keeps each
    call within the pages one extract call reads.

    Args:
        missing_keys_df: The missing test keys from `_pick_web_test_keys`.
        known_keys_df: The known test keys from `_pick_web_test_keys`.
        key_columns: The key columns, e.g. ["model_slug"].
        target_columns: The target columns the step fills, e.g.
            ["context_window_tokens"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL with key column names in
            braces, e.g. "{model_slug} context window".
        extract_instructions: One instruction per target column, e.g.
            {"context_window_tokens": "Context window in tokens, e.g.
            200000"}.

    Returns:
        The found values of the missing test keys and of the known test
        keys, each in the shape `_extract_test_key_values` returns.
    """
    # the missing and known test keys stacked into one list of keys, each key
    # once, so a key of both kinds gets one request
    test_keys_df = pl.concat(
        [missing_keys_df.select(key_columns), known_keys_df.select(key_columns)]
    ).unique(maintain_order=True)
    # fetch looks up only rows with a missing target value, so every target
    # column is empty here, which also hides the known keys' values
    test_rows_lf = test_keys_df.lazy().with_columns(
        pl.lit(None).alias(column) for column in target_columns
    )
    fetched_lf = fetch(
        test_rows_lf, target_columns, key_columns, source_type, request_template
    )
    # extract runs once per kind, so the missing and known keys' results
    # stay apart
    return (
        _extract_test_key_values(
            fetched_lf, missing_keys_df, key_columns, extract_instructions
        ),
        _extract_test_key_values(
            fetched_lf, known_keys_df, key_columns, extract_instructions
        ),
    )


def _count_web_lookup_results(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    rows_covered: dict[str, list[Any]],
    keys_df: pl.DataFrame,
    missing_found_df: pl.DataFrame,
    known_found_df: pl.DataFrame,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, pl.Series],
    dict[str, pl.Expr],
]:
    """Count what a web lookup step would fill, per column and per site.

    The counts per target column:
    - missing: the column's empty cells, not counting cells a parent
      step fills. Exact.
    - row excluded by step filter, target key empty: missing cells
      outside rows_covered, and missing cells whose key is empty and not
      filled by a parent. Exact.
    - filled: the cells of the tested keys the web found a value for,
      plus the cells of the untested keys counted as filled. Of the
      untested keys, round(found / tested x untested) are chosen at
      random to count as filled, found and tested being the numbers of
      tested keys. Exact when every key was tested, else an estimate.
    - no web page returned, value not found in web source: the cells of
      the tested keys without a page or a value, plus the cells of the
      untested keys not counted as filled, split in the same shares as
      the tested keys. Exact when every key was tested, else estimates.
    Untested keys are the keys the step looks up that were not in the
    sample tested on the web, including every key a parent fills, which
    cannot be tested. A found value counts only when it reads as the
    column's type, the way the step reads it.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per key and target column, from `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["context_window_tokens"].
        key_columns: The key columns, e.g. ["model_slug"].
        rows_covered: The filter column values a row must have to be looked
            up, e.g. {"provider": ["Anthropic"]}; empty for every row.
        keys_df: The rows to look up grouped by key, from
            `_group_target_by_web_key`. Per target column it holds each
            key's missing cell count, their row ids, and the value the
            key's rows already hold in that column, which the web's value
            is compared with. The keys a parent fills are flagged in
            `__key_filled_by_parent`.
        missing_found_df: The missing test keys with what extract found,
            from `_look_up_web_test_keys`, collected. Per test key
            `__page_returned` and per column the found text and its URL in
            `<column>_url`.
        known_found_df: The known test keys with what extract found, the
            same way.

    Returns:
        Four values:
        - column_results: per target column its counts, with the causes
          only when any. filled_using_parent_values is there only when
          cells of keys a parent fills count as filled, and estimated only
          when some keys were untested.
        - sources: per site the found values it gave, the most first.
        - filled_row_ids: per target column the row ids of the cells this
          step counts as filled, as many as filled, for the check's record.
          Cells parent steps fill are not in it.
        - exact_cause_exprs: per target column the expression that gives
          the cause of each missing cell that needs no request, "row
          excluded by step filter" or "target key empty", exact over every
          row of target_lf and null in its other rows. Used to pick the
          still-missing examples with these two causes.
        Example:
            ([{"column": "context_window_tokens", "missing": 10,
               "filled": 9, "cells_not_filled_count": 1,
               "causes": {"value not found in web source": 1},
               "known_values_to_look_up": 4, "known_values_tested": 4,
               "known_compared": 4,
               "known_agreeing": 4, "missing_values_to_look_up": 10,
               "missing_values_tested": 8, "missing_values_found": 7,
               "estimated": True}],
             [{"site": "inworld.ai", "values_from_source": 4,
               "known_values_from_source": 3,
               "known_values_from_source_agreeing": 3}],
             {"context_window_tokens": Series([0, 2, 3, 5, 6, 7, 8, 9,
               11])},
             {"context_window_tokens": <exact cause expression>})
    """
    target_schema = target_lf.collect_schema()

    # ============================================================
    #  CAUSES THAT NEED NO SAMPLE — count per column the missing
    #  cells outside the filter and with an empty key, over every
    #  row of the target
    # ============================================================
    # True for a row whose value in every filter column is one of that
    # column's listed values; True for every row when there is no filter
    row_in_filter = pl.lit(True)
    for filter_column, filter_values in rows_covered.items():
        # an empty filter cell holds none of the listed values, so its row
        # is outside the filter, False rather than null
        row_in_filter = row_in_filter & pl.col(filter_column).is_in(
            filter_values
        ).fill_null(False)
    key_columns_not_null = pl.all_horizontal(pl.col(key_columns).is_not_null())
    key_filled_by_parent = _build_key_filled_by_parent_check(key_columns)
    exact_count_exprs = []
    exact_cause_exprs = {}
    for column in target_columns:
        # a cell a parent fills is the parent's to fill, not this step's
        missing = pl.col(column).is_null() & ~pl.col(
            f'__parent_filled_{column}'
        )
        missing_outside_filter = missing & ~row_in_filter
        missing_with_empty_key = (
            missing
            & row_in_filter
            & ~key_columns_not_null
            # a row whose empty key a parent fills is looked up once the
            # parent has run, so its key does not count as empty
            & ~key_filled_by_parent
        )
        # the cause of a missing cell that needs no request, null elsewhere,
        # from the same two conditions the causes are counted with
        exact_cause_exprs[column] = (
            pl.when(missing_outside_filter)
            .then(pl.lit('row excluded by step filter'))
            .when(missing_with_empty_key)
            .then(pl.lit('target key empty'))
        )
        exact_count_exprs.append(
            pl.struct(
                missing.sum().alias('missing'),
                missing_outside_filter.sum().alias('outside filter'),
                missing_with_empty_key.sum().alias('empty key'),
            ).alias(column)
        )
    # every column's counts in one pass, as one dict per column
    exact_counts = (
        target_lf.select(exact_count_exprs).collect().row(0, named=True)
    )

    column_results = []
    # one frame per column of its found values with their site and, for a
    # known key, whether the value agreed, for the sources of the whole step
    source_frames = []
    # per column the row ids of the cells this step counts as filled
    filled_row_ids: dict[str, pl.Series] = {}
    for column in target_columns:
        missing_count_column_name = f'__missing_count_{column}'
        known_column_name = f'__known_{column}'
        # extract's found text read as the column's type, the way the step
        # reads it, and null when it does not read, e.g. "about 1M" for a
        # number column
        found_value = _cast_to_column(
            pl.col(column), pl.String, target_schema[column]
        ).alias('__found')
        # the site of the page extract cites for the value, from the URL
        # column extract returns next to it; the regex matches the host
        # without "www.", e.g. "requesty.ai" from
        # "https://www.requesty.ai/models/azure/gpt-4.1-nano"
        site = (
            pl.col(f'{column}_url')
            .str.extract(r'^[a-z]+://(?:www\.)?([^/:?#]+)', 1)
            .fill_null('no URL given')
            .alias('site')
        )

        # ============================================================
        #  KNOWN VALUES — join the known test keys' found values to
        #  their known values and count how many agree
        # ============================================================
        # the known test keys that hold a known value in this column
        known_df = (
            known_found_df.join(
                keys_df.select(*key_columns, known_column_name),
                on=key_columns,
                how='left',
            )
            .filter(pl.col(known_column_name).is_not_null())
            .with_columns(found_value, site)
        )
        # a known value is compared when extract found a readable value
        # for its key, and agrees when the two match (numbers at the
        # column's usual decimals, text exactly)
        compared_df = known_df.filter(pl.col('__found').is_not_null())
        if compared_df.height:
            agrees = _build_match_check(
                compared_df.lazy(), known_column_name, pl.col('__found')
            )
        else:
            agrees = pl.lit(False)
        compared_df = compared_df.with_columns(agrees.alias('__agrees'))

        # ============================================================
        #  MISSING VALUES — count what the sample keys fill, then choose
        #  at random which untested keys count as filled, at the sample
        #  keys' found share
        # ============================================================
        # In the names below, sample_ is about the keys tested on the web,
        # and target_ about all keys and cells the step looks up in the
        # target, some of them estimates when keys were left untested

        # per key the row ids of its missing cells in this column. The
        # check's record needs them, so it lists exactly the cells this step
        # counts as filled
        missing_ids_column_name = f'__missing_ids_{column}'
        # all keys with a missing cell in this column, keys a parent fills
        # included
        target_keys_df = keys_df.filter(pl.col(missing_count_column_name) > 0)
        # the sample keys missing this column, one row per key with what the
        # web found for it, its missing cells and their row ids, e.g.
        #   model_slug | __page_returned | __found | site
        #   claude-a   | true            | 200000  | platform.claude.com
        #   claude-b   | false           | null    | no URL given
        #   ... and __missing_count_<column> 2, 1 and
        #   __missing_ids_<column> [0, 3], [1]
        sample_keys_df = (
            missing_found_df.join(
                keys_df.select(
                    *key_columns,
                    missing_count_column_name,
                    missing_ids_column_name,
                ),
                on=key_columns,
                how='left',
            )
            .filter(pl.col(missing_count_column_name) > 0)
            .with_columns(found_value, site)
        )
        sample_found_keys_df = sample_keys_df.filter(
            pl.col('__found').is_not_null()
        )
        # the keys not tested on the web, all keys minus the sample keys. A
        # key a parent fills has an empty key part, which equals nothing in
        # a join, so the anti join always keeps it
        untested_keys_df = target_keys_df.join(
            sample_keys_df.select(key_columns), on=key_columns, how='anti'
        )
        # a running number per untested key, 0, 1, 2, ..., so the keys
        # counted as filled below can be told from the others; a join on the
        # key columns cannot match the keys a parent fills
        untested_keys_df = untested_keys_df.with_row_index('__untested_number')

        # the share of sample keys the web found a value for, which the
        # untested keys are taken to have too
        if sample_keys_df.height:
            sample_found_share = (
                sample_found_keys_df.height / sample_keys_df.height
            )
        # no sample key, since every key comes from a parent and none can be
        # looked up yet; all count as filled, an upper bound, and the column
        # passes unverified
        elif untested_keys_df['__key_filled_by_parent'].all():
            sample_found_share = 1.0
        # no sample key, though keys exist now. _pick_web_test_keys always
        # tests one, so this does not happen. If it did, the share above
        # would count every key as filled with nothing looked up, so it is 0
        else:
            sample_found_share = 0.0
        # the untested keys that count as filled, round(found / tested x
        # untested) of them chosen at random without repeats, e.g. 84 of 112
        # when 6 of 8 sample keys were found
        target_untested_keys_filled_df = untested_keys_df.sample(
            n=round(sample_found_share * untested_keys_df.height)
        )

        # a found key fills all its missing cells, so every count below is
        # in cells, each key weighted by its missing count
        target_requested_cells = target_keys_df[missing_count_column_name].sum()
        # the found sample keys' cells, exact, and the untested keys' cells
        # that count as filled, an estimate
        target_filled_cells = (
            sample_found_keys_df[missing_count_column_name].sum()
            + target_untested_keys_filled_df[missing_count_column_name].sum()
        )
        # the filled cells whose key a parent fills, so they wait for it
        target_filled_using_parent_values_cells = (
            target_untested_keys_filled_df.filter(
                pl.col('__key_filled_by_parent')
            )[missing_count_column_name].sum()
        )
        # the sample cells the web found no value for, and those of them
        # whose request returned no page
        sample_failed_cells = sample_keys_df.filter(
            pl.col('__found').is_null()
        )[missing_count_column_name].sum()
        sample_no_page_cells = sample_keys_df.filter(
            ~pl.col('__page_returned')
        )[missing_count_column_name].sum()
        # the target cells not counted as filled, sample and untested alike
        target_not_filled_cells = target_requested_cells - target_filled_cells
        # the sample's no-page share of its failed cells, applied to the
        # target cells not filled, e.g. 30 cells give 15 when 1 of 2 failed
        # sample cells got no page. Exact when every key was tested
        target_no_page_cells = (
            round(
                target_not_filled_cells
                * sample_no_page_cells
                / sample_failed_cells
            )
            if sample_failed_cells
            else 0
        )
        # the other cells not filled got a page without the value. Taking
        # them as the rest makes filled and the causes add up to the
        # column's missing cells, whatever the rounding
        target_not_found_cells = target_not_filled_cells - target_no_page_cells
        # the row ids of the cells counted as filled, as many as
        # target_filled_cells
        filled_row_ids[column] = (
            # stacks the two columns of id lists into one
            pl.concat(
                [
                    sample_found_keys_df[missing_ids_column_name],
                    target_untested_keys_filled_df[missing_ids_column_name],
                ]
            )
            # one id per row, and an empty list gives no row
            .explode(empty_as_null=False)
            .cast(pl.UInt32)
            # the ids in target order
            .sort()
        )

        # ============================================================
        #  COLUMN RESULT — build the column's counts, the fields every
        #  check tool returns first, then the web lookup fields
        # ============================================================
        missing_count = exact_counts[column]['missing']
        result: dict[str, Any] = {
            'column': column,
            'missing': missing_count,
            'filled': target_filled_cells,
        }
        if target_filled_using_parent_values_cells:
            result['filled_using_parent_values'] = (
                target_filled_using_parent_values_cells
            )
        result['cells_not_filled_count'] = missing_count - target_filled_cells
        # the causes in the order they are checked, only those with cells
        cause_counts = {
            'row excluded by step filter': exact_counts[column][
                'outside filter'
            ],
            'target key empty': exact_counts[column]['empty key'],
            'no web page returned': target_no_page_cells,
            'value not found in web source': target_not_found_cells,
        }
        causes = {}
        for cause, cell_count in cause_counts.items():
            if cell_count:
                causes[cause] = cell_count
        if causes:
            result['causes'] = causes
        result['known_values_to_look_up'] = keys_df.filter(
            pl.col(known_column_name).is_not_null()
        ).height
        result['known_values_tested'] = known_df.height
        result['known_compared'] = compared_df.height
        result['known_agreeing'] = int(compared_df['__agrees'].sum())
        result['missing_values_to_look_up'] = target_keys_df.height
        result['missing_values_tested'] = sample_keys_df.height
        result['missing_values_found'] = sample_found_keys_df.height
        # untested keys make filled and the two web causes estimates, which
        # the plan review page marks as such
        if untested_keys_df.height:
            result['estimated'] = True
        column_results.append(result)

        # the found values of this column for the sources, missing then known
        source_frames.append(
            sample_found_keys_df.select(
                'site',
                pl.lit(False).alias('is_known'),
                pl.lit(False).alias('agrees'),
            )
        )
        source_frames.append(
            compared_df.select(
                'site',
                pl.lit(True).alias('is_known'),
                pl.col('__agrees').alias('agrees'),
            )
        )

    # ============================================================
    #  SOURCES — group the found values of all columns by site and
    #  count them per site
    # ============================================================
    # per site its found values over all columns, the most first
    sources_df = (
        pl.concat(source_frames)
        .group_by('site')
        .agg(
            pl.len().alias('values_from_source'),
            pl.col('is_known').sum().alias('known_values_from_source'),
            pl.col('agrees').sum().alias('known_values_from_source_agreeing'),
        )
        .sort(['values_from_source', 'site'], descending=[True, False])
    )
    return (
        column_results,
        sources_df.to_dicts(),
        filled_row_ids,
        exact_cause_exprs,
    )


def _write_web_lookup_summary(
    column_results: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    rows_covered: dict[str, list[Any]],
    target_row_count: int,
    covered_row_count: int,
    request_template: str,
    request_count: int,
    cost_usd: float,
    depends_on: list[str],
) -> str:
    """Write what check_web_lookup_step found, in sections.

    Args:
        column_results: The counts per target column, as
            `_count_web_lookup_results` returns them.
        sources: The found values per site, as it returns them.
        rows_covered: The filter column values a row must have to be looked
            up, e.g. {"provider": ["Anthropic"]}; empty for every row.
        target_row_count: The rows of the target dataset, e.g. 160.
        covered_row_count: The rows the filter selects, e.g. 130; equal to
            target_row_count without a filter.
        request_template: The search query or URL with key column names in
            braces, e.g. "{model_slug} context window".
        request_count: The requests the step sends, from
            `_count_web_requests`.
        cost_usd: What the step would cost in dollars, e.g. 1.44.
        depends_on: The step's parents, named where a count depends on
            their fills, e.g. ["step_1"], or [] without parents.

    Returns:
        The summary, with a section on the rows the step looks up when
        rows_covered limits them, two per column (Missing cells, Known
        values), one on requests and cost and one on sources, e.g.
        "Rows covered by the filter
        The target dataset has 160 rows. `rows_covered` limits this step to
        the 130 rows whose `provider` is Anthropic or Google. ...

        `context_window_tokens`

        Missing cells
        The rows this step looks up hold 143 missing `context_window_tokens`
        cells, under 120 keys. This check looked up a random sample of 8 of
        these keys, and this web lookup step found the value for 6 of the 8.
        Estimated from these shares, it would fill about 110 of the 143
        cells and leave about 33 empty.
        ..."
    """
    sections = []

    # ============================================================
    #  ROWS COVERED — the rows the filter selects and the missing
    #  cells of each column inside and outside them
    # ============================================================
    if rows_covered:
        # the filter as a sentence part, e.g. "`provider` is Anthropic or
        # Google and `modality` is text"
        filter_text = ' and '.join(
            f'`{column}` is {" or ".join(str(value) for value in values)}'
            for column, values in rows_covered.items()
        )
        # per column the missing cells inside the filter, e.g. "143 of the
        # 150 missing `context_window_tokens` cells", and outside, e.g. "7
        # `context_window_tokens` cells"
        inside_texts, outside_texts = [], []
        for column_result in column_results:
            outside_count = column_result.get('causes', {}).get(
                'row excluded by step filter', 0
            )
            inside_texts.append(
                f'{column_result["missing"] - outside_count:,} of the '
                f'{column_result["missing"]:,} missing '
                f'`{column_result["column"]}` cells'
            )
            outside_texts.append(
                f'{outside_count:,} `{column_result["column"]}` cells'
            )
        sections.append(
            'Rows covered by the filter\n'
            f'The target dataset has {target_row_count:,} rows. '
            f'`rows_covered` limits this step to the {covered_row_count:,} '
            f'rows whose {filter_text}. These {covered_row_count:,} rows hold '
            f'{" and ".join(inside_texts)}. The other '
            f'{" and ".join(outside_texts)} are in the '
            f'{target_row_count - covered_row_count:,} rows this step does '
            'not look up.'
        )

    # ============================================================
    #  PER COLUMN — what the sampled missing keys and the sampled
    #  known keys showed, with the fill estimated from the shares
    # ============================================================
    for column_result in column_results:
        column = column_result['column']
        causes = column_result.get('causes', {})
        empty_key_count = causes.get('target key empty', 0)
        # the missing cells under the keys the step looks up, so without
        # the cells outside the filter and those with an empty key
        looked_up_count = (
            column_result['missing']
            - causes.get('row excluded by step filter', 0)
            - empty_key_count
        )
        key_count = column_result['missing_values_to_look_up']
        tested_count = column_result['missing_values_tested']
        found_count = column_result['missing_values_found']
        filled = column_result['filled']
        is_sample = tested_count < key_count
        # the parents named where a count depends on them, e.g. "step_1
        # fills" or "step_1 and step_2 fill"
        parents_text = (
            f'{_join_step_ids(depends_on)} '
            f'{"fills" if len(depends_on) == 1 else "fill"}'
        )
        missing_lines = [
            f'The rows this step looks up hold {looked_up_count:,} missing '
            f'`{column}` cells, under {key_count:,} distinct keys.'
        ]
        # parents fill every missing cell of the column, so nothing is left
        if column_result['missing'] == 0:
            missing_lines = [f'No missing `{column}` value is left to fill.']
        # every key comes from a parent, so none could be tested, and all
        # their cells count as filled
        elif key_count and not tested_count:
            missing_lines.append(
                f'None of these keys can be looked up yet, since '
                f'{parents_text} them, so this check counts all {filled:,} '
                'cells as filled, the upper bound of what this step can fill.'
            )
        elif is_sample:
            missing_lines.append(
                f'This check looked up a random sample of {tested_count} of '
                f'these keys, and this web lookup step found the value for '
                f'{found_count} of the {tested_count}. Estimated from these '
                f'shares, it would fill about {filled:,} of the '
                f'{looked_up_count:,} cells and leave about '
                f'{looked_up_count - filled:,} empty.'
            )
        elif key_count:
            missing_lines.append(
                f'This check looked up all {tested_count} of these keys, and '
                f'this web lookup step found the value for {found_count} of '
                f'the {tested_count}, so it fills {filled:,} of the '
                f'{looked_up_count:,} cells and leaves '
                f'{looked_up_count - filled:,} empty.'
            )
        # filled cells under keys a parent fills, named when some keys were
        # tested; with none tested, the sentence above says so already
        using_parent_values_count = column_result.get(
            'filled_using_parent_values', 0
        )
        if using_parent_values_count and tested_count:
            depend_text = (
                '1 of the cells it would fill depends'
                if using_parent_values_count == 1
                else f'{using_parent_values_count:,} of the cells it would '
                'fill depend'
            )
            missing_lines.append(
                f'{depend_text} on values that {parents_text}.'
            )
        if empty_key_count:
            missing_lines.append(
                f'{empty_key_count:,} more missing cells are in rows with an '
                'empty key, which cannot be looked up.'
            )
        # the column's heading and its full Missing cells section
        sections.append(
            f'`{column}`\n\nMissing cells\n' + ' '.join(missing_lines)
        )

        known_key_count = column_result['known_values_to_look_up']
        known_tested_count = column_result['known_values_tested']
        known_compared_count = column_result['known_compared']
        known_agreeing_count = column_result['known_agreeing']
        if not known_tested_count:
            known_text = (
                f'No row this step looks up holds a known `{column}`, so the '
                'values it finds could not be verified.'
            )
        else:
            sample_text = (
                f'a random sample of {known_tested_count}'
                if known_tested_count < known_key_count
                else f'all {known_tested_count}'
            )
            known_text = (
                f'This check also looked up {sample_text} keys with a known '
                f'`{column}`, with the known values hidden. '
            )
            if known_compared_count:
                known_text += (
                    f'This web lookup step found a value for '
                    f'{known_compared_count} of the {known_tested_count}, and '
                    f'{known_agreeing_count} of those {known_compared_count} '
                    'agree with the known values.'
                )
            else:
                known_text += (
                    'This web lookup step found no value for any of them, so '
                    'the values it finds could not be verified.'
                )
        sections.append('Known values\n' + known_text)

    # ============================================================
    #  REQUESTS AND COST — how many requests the step sends and
    #  what they cost
    # ============================================================
    # a step with several columns sends its requests for all of them, so
    # the counts are said to cover all columns, e.g. "4 requests for all
    # its columns"
    has_several_columns = len(column_results) > 1
    if _sends_one_request(request_template):
        request_text = (
            'one request for all its keys and columns'
            if has_several_columns
            else 'one request for all its keys'
        )
    else:
        # the columns the request names in braces, e.g. "`model_slug`"
        request_columns = dict.fromkeys(
            placeholder
            for _, placeholder, _, _ in string.Formatter().parse(
                request_template
            )
            if placeholder
        )
        columns_text = ' for all its columns' if has_several_columns else ''
        request_text = (
            f'{request_count:,} requests{columns_text}, one per '
            + ' and '.join(f'`{column}`' for column in request_columns)
        )
    # a cost that rounds to $0.00, e.g. one page, reads as less than a cent
    cost_text = (
        f'about ${cost_usd:.2f}' if cost_usd >= 0.01 else 'less than $0.01'
    )
    sections.append(
        'Requests and cost\n'
        f'This step sends {request_text}, and would cost {cost_text}.'
    )

    # ============================================================
    #  SOURCES — the sites the found values came from, the most
    #  first, with how their known values agreed
    # ============================================================
    if not sources:
        sections.append('Sources\nNo values were found.')
    else:
        source_texts = []
        for source in sources[:CHECK_EXAMPLE_ROW_COUNT]:
            # e.g. "inworld.ai (4 values, 3 of 3 known values agreeing)"
            known_text = (
                f', {source["known_values_from_source_agreeing"]} of '
                f'{source["known_values_from_source"]} known values agreeing'
                if source['known_values_from_source']
                else ''
            )
            source_texts.append(
                f'{source["site"]} ({source["values_from_source"]} values'
                f'{known_text})'
            )
        sources_text = (
            'Across all columns, most' if has_several_columns else 'Most'
        ) + f' found values came from {source_texts[0]}'
        # the sites after the first joined with commas and a final "and",
        # e.g. "requesty.ai (2 values) and prompthub.us (2 values)"
        later_source_texts = source_texts[1:]
        if later_source_texts:
            later_sources_text = ' and '.join(
                [', '.join(later_source_texts[:-1]), later_source_texts[-1]]
                if len(later_source_texts) > 1
                else later_source_texts
            )
            sources_text += f', then {later_sources_text}'
        sections.append(f'Sources\n{sources_text}.')
    return '\n\n'.join(sections)


def _build_web_lookup_example(
    tested_row: dict[str, Any],
    key_columns: list[str],
    target_columns: list[str],
    parent_steps: dict[str, list[str]],
) -> dict[str, dict[str, Any]]:
    """Build one example row of a web lookup step for the planner.

    Args:
        tested_row: A key's row, as `_pick_web_lookup_examples` reads it.
            For a tested key, per target column its known value in
            `__known_<column>`, the found value read as the column's type
            in `__found_<column>` and its URL in `<column>_url`. For a key
            a parent fills, `__key_filled_by_parent` True and per target
            column its missing cell count in `__missing_count_<column>`.
        key_columns: The key columns, e.g. ["model_slug"].
        target_columns: The target columns the step fills, e.g.
            ["context_window_tokens"].
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"model_slug": ["step_1"]}, or {} without parents.

    Returns:
        The key with the target's values, and per target column the value
        the web gave with its URL, both null when nothing was found, e.g.
        {"target": {"model_slug": "claude-opus-5-5",
        "context_window_tokens": None}, "web": {"context_window_tokens":
        1000000, "context_window_tokens_url": "https://platform..."}}. For
        a key a parent fills, the empty key part shows "<filled by
        step_1>", and each missing column's web value and URL "<filled
        once step_1 fills model_slug>".
    """
    # a key a parent fills has no web value yet, so markers stand in for
    # the empty key parts and for what the web would find
    if tested_row['__key_filled_by_parent']:
        # the empty key parts and the parents that fill them, e.g.
        # "step_1 fills model_slug"
        empty_key_columns = [
            key_column
            for key_column in key_columns
            if tested_row[key_column] is None
        ]
        key_from_parents_text = ' and '.join(
            f'{" or ".join(parent_steps[key_column])} fills {key_column}'
            for key_column in empty_key_columns
        )
        target_values = {
            key_column: (
                f'<filled by {" or ".join(parent_steps[key_column])}>'
                if key_column in empty_key_columns
                else tested_row[key_column]
            )
            for key_column in key_columns
        }
        web_values = {}
        for target_column in target_columns:
            target_values[target_column] = None
            # a column the row is missing gets the marker for its value and
            # its URL, both known once the parent fills the key
            marker = (
                f'<filled once {key_from_parents_text}>'
                if tested_row[f'__missing_count_{target_column}']
                else None
            )
            web_values[target_column] = marker
            web_values[f'{target_column}_url'] = marker
        return {'target': target_values, 'web': web_values}

    # tested_row is one test key the picker chose, with what the check
    # learned about it; the example starts with the key's own values
    target_values = {
        key_column: tested_row[key_column] for key_column in key_columns
    }
    web_values = {}
    for target_column in target_columns:
        target_values[target_column] = tested_row[f'__known_{target_column}']
        found_value = tested_row[f'__found_{target_column}']
        web_values[target_column] = found_value
        # a URL only next to a value, since a found text the column cannot
        # read counts as not found and its URL would point to nothing used
        web_values[f'{target_column}_url'] = (
            tested_row[f'{target_column}_url']
            if found_value is not None
            else None
        )
    # the example of one key, its target values next to what the web found
    # for it
    return {'target': target_values, 'web': web_values}


def _pick_rows_column_by_column(
    rows_df: pl.DataFrame,
    conditions: list[pl.Expr],
    row_count: int,
) -> list[dict[str, Any]]:
    """Pick rows taking the columns in turn, so each column shows up.

    Args:
        rows_df: The rows to pick from, one per tested key, in random order.
        conditions: One filter per target column, which a row passes when
            it is a good example for that column. E.g. for filled examples,
            a key whose `context_window_tokens` is missing and was found on
            the web.
        row_count: The most rows to pick, e.g. 5.

    Returns:
        Up to row_count rows as dicts, each key once, in the order picked.
        With columns A and B the first row shows A, the second B, the third
        A again, as long as rows qualify.
    """
    # each row with a number and one true or false flag per column, telling
    # whether the row can show that column, so each turn filters on a flag
    flag_columns = [f'__shows_{index}' for index in range(len(conditions))]
    flagged_rows_df = rows_df.with_row_index('__row_number').with_columns(
        condition.alias(flag_column)
        for condition, flag_column in zip(conditions, flag_columns)
    )
    picked_numbers: list[int] = []
    # each pass gives every column one turn; a pass that picks nothing ends
    # the picking, since no column has a row left
    while len(picked_numbers) < row_count:
        picked_in_pass = False
        for flag_column in flag_columns:
            if len(picked_numbers) == row_count:
                break
            candidates_df = flagged_rows_df.filter(
                pl.col(flag_column)
                & ~pl.col('__row_number').is_in(picked_numbers)
            )
            # the rows come in random order, so the first is a random pick
            if candidates_df.height:
                picked_numbers.append(candidates_df['__row_number'][0])
                picked_in_pass = True
        if not picked_in_pass:
            break

    # the picked rows by their number, without the number and the flags,
    # e.g. {3: {"model_slug": "claude-opus-5-5", ...}}
    helper_columns = {'__row_number', *flag_columns}
    picked_rows_df = flagged_rows_df.filter(
        pl.col('__row_number').is_in(picked_numbers)
    )
    picked_rows_by_number = {}
    for row in picked_rows_df.iter_rows(named=True):
        picked_rows_by_number[row['__row_number']] = {
            name: value
            for name, value in row.items()
            if name not in helper_columns
        }
    # in the order picked, so the shown columns take turns
    return [picked_rows_by_number[number] for number in picked_numbers]


def _pick_web_lookup_examples(
    keys_df: pl.DataFrame,
    missing_found_df: pl.DataFrame,
    known_found_df: pl.DataFrame,
    key_columns: list[str],
    target_columns: list[str],
    target_schema: pl.Schema,
    parent_steps: dict[str, list[str]],
    target_lf: pl.LazyFrame,
    rows_covered: dict[str, list[Any]],
    exact_cause_exprs: dict[str, pl.Expr],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick example rows of a web lookup step for the planner.

    Args:
        keys_df: The rows to look up grouped by key, from
            `_group_target_by_web_key`, with per column each key's missing
            cells and known value, and the keys a parent fills flagged in
            `__key_filled_by_parent`.
        missing_found_df: The missing test keys with what extract found,
            from `_look_up_web_test_keys`, collected.
        known_found_df: The known test keys with what extract found, the
            same way.
        key_columns: The key columns, e.g. ["model_slug"].
        target_columns: The target columns the step fills, e.g.
            ["context_window_tokens"].
        target_schema: The target dataset's column types, to read the found
            values the way the step writes them.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"model_slug": ["step_1"]}, or {} without parents.
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per key and target column, from `_mark_parent_fills`.
        rows_covered: The filter column values a row must have to be looked
            up, e.g. {"provider": ["Anthropic"]}; empty for every row.
        exact_cause_exprs: Per target column the expression that gives the
            cause of each missing cell that needs no request, as
            `_count_web_lookup_results` returns it.

    Returns:
        Up to 5 tested missing keys the web found a value for, then keys a
        parent fills up to 5 in all, and up to 5 tested known keys the web
        found a value for, those that disagree first, each as
        `_build_web_lookup_example` builds it. And up to 5 rows the step
        leaves empty, with the cause per target column after the values,
        at least one row for each cause found: target rows outside the
        filter or with an empty key, and tested keys the web found no
        value for.
    """
    tested_dfs = []
    for found_df in (missing_found_df, known_found_df):
        tested_dfs.append(
            found_df.join(keys_df, on=key_columns, how='left')
            .with_columns(
                _cast_to_column(
                    pl.col(target_column),
                    pl.String,
                    target_schema[target_column],
                ).alias(f'__found_{target_column}')
                for target_column in target_columns
            )
            .sample(fraction=1.0, shuffle=True)
        )
    missing_rows_df, known_rows_df = tested_dfs

    # --- Filled examples ---
    # per column, a key that misses the column and got a readable value
    missing_filled_conditions = [
        (pl.col(f'__missing_count_{target_column}') > 0)
        & pl.col(f'__found_{target_column}').is_not_null()
        for target_column in target_columns
    ]
    # up to 5 tested missing keys the web found a value for, each a dict of
    # its row, taking the columns in turn so each found column shows
    filled_rows = _pick_rows_column_by_column(
        missing_rows_df, missing_filled_conditions, CHECK_EXAMPLE_ROW_COUNT
    )
    # rows the web found values for show real values, so they come first;
    # keys a parent fills only fill up the five, at random, which still
    # beats showing no example at all
    if len(filled_rows) < CHECK_EXAMPLE_ROW_COUNT:
        # the keys a parent fills whose row misses a target column
        waiting_keys_df = keys_df.filter(
            pl.col('__key_filled_by_parent'),
            pl.any_horizontal(
                pl.col(f'__missing_count_{target_column}') > 0
                for target_column in target_columns
            ),
        )
        filled_rows += (
            waiting_keys_df.sample(fraction=1.0, shuffle=True)
            .head(CHECK_EXAMPLE_ROW_COUNT - len(filled_rows))
            .to_dicts()
        )

    # --- Known examples ---
    # per column, a key whose known value and found value can be compared,
    # and one where they differ, using the same comparison as the counts
    compared_conditions = []
    disagreeing_conditions = []
    for target_column in target_columns:
        compared = (
            pl.col(f'__known_{target_column}').is_not_null()
            & pl.col(f'__found_{target_column}').is_not_null()
        )
        # the rows where __known_ and __found_ are both not null, so the
        # known keys the web found a value for in this column
        compared_rows_lf = known_rows_df.lazy().filter(compared)
        if compared_rows_lf.select(pl.len()).collect().item():
            # a boolean expression per row, True where __found_ equals
            # __known_ (numbers at the column's usual decimals), so where the
            # web's value is right
            agrees = _build_match_check(
                compared_rows_lf,
                f'__known_{target_column}',
                pl.col(f'__found_{target_column}'),
            )
        # no known key got a value from the web in this column, or the
        # column has no known keys, so a constant False, since there are no
        # compared rows to read the decimals from
        else:
            agrees = pl.lit(False)
        compared_conditions.append(compared)
        disagreeing_conditions.append(compared & ~agrees)
    # an agreeing example disagrees in no column, so no key is in both lists
    disagrees_anywhere = pl.any_horizontal(disagreeing_conditions)
    agreeing_conditions = [
        compared & ~disagrees_anywhere for compared in compared_conditions
    ]
    # up to three disagreeing keys first, so a failed column shows its
    # evidence, then agreeing ones up to five in all
    disagreeing_rows = _pick_rows_column_by_column(
        known_rows_df, disagreeing_conditions, MAX_DISAGREEING_EXAMPLE_ROWS
    )
    agreeing_rows = _pick_rows_column_by_column(
        known_rows_df,
        agreeing_conditions,
        CHECK_EXAMPLE_ROW_COUNT - len(disagreeing_rows),
    )

    # _build_web_lookup_example turns each picked row into one
    # {"target", "web"} dict
    filled_examples = [
        _build_web_lookup_example(
            row, key_columns, target_columns, parent_steps
        )
        for row in filled_rows
    ]
    known_examples = [
        _build_web_lookup_example(
            row, key_columns, target_columns, parent_steps
        )
        for row in disagreeing_rows + agreeing_rows
    ]

    # --- Rows the step leaves empty ---
    cause_columns = [f'__cause_{column}' for column in target_columns]
    filter_columns = list(rows_covered)
    # the target rows with their key, filter and target columns and the
    # causes that need no request, e.g. {"model_slug": "gpt-4.1-2025-04-14",
    # "provider": "OpenAI", ..., "__cause_context_window_tokens": "row
    # excluded by step filter"}; rows that look the same show once
    target_rows_lf = target_lf.select(
        *key_columns,
        *filter_columns,
        *target_columns,
        *[
            cause_expr.alias(f'__cause_{column}')
            for column, cause_expr in exact_cause_exprs.items()
        ],
    ).unique(maintain_order=True)
    # the tested missing keys with the cause of each column the web found
    # no value for, "no web page returned" when the key's request got no
    # page, else "value not found in web source", and null elsewhere
    tested_rows_df = missing_rows_df.with_columns(
        pl.when(
            (pl.col(f'__missing_count_{column}') > 0)
            & pl.col(f'__found_{column}').is_null()
        )
        .then(
            pl.when(pl.col('__page_returned'))
            .then(pl.lit('value not found in web source'))
            .otherwise(pl.lit('no web page returned'))
        )
        .alias(f'__cause_{column}')
        for column in target_columns
    )
    # per cause up to 5 random rows with it in any target column, each with
    # True when it is a tested key, e.g. {"target key empty": [(row,
    # False)], "no web page returned": [(row, True), (row, True)]}
    rows_by_cause: dict[str, list[tuple[dict[str, Any], bool]]] = {}
    for cause in WEB_NOT_FILLED_CAUSES:
        has_cause = pl.any_horizontal(
            pl.col(cause_column) == cause for cause_column in cause_columns
        )
        # the first two causes are read from the target, the last two from
        # the tested keys, which are already in random order
        if cause in ('row excluded by step filter', 'target key empty'):
            cause_rows_df = target_rows_lf.filter(has_cause).collect()
            cause_rows_df = cause_rows_df.sample(
                n=min(CHECK_EXAMPLE_ROW_COUNT, cause_rows_df.height)
            )
            from_tested_keys = False
        else:
            cause_rows_df = tested_rows_df.filter(has_cause).head(
                CHECK_EXAMPLE_ROW_COUNT
            )
            from_tested_keys = True
        rows_by_cause[cause] = [
            (row, from_tested_keys) for row in cause_rows_df.to_dicts()
        ]
    # one row for each cause some row has, so every cause found shows
    picked_rows = []
    for cause_rows in rows_by_cause.values():
        if cause_rows:
            picked_rows.append(cause_rows.pop(0))
    # more rows up to five, tested keys first, since they show what the web
    # found, then target rows
    for cause in (
        'no web page returned',
        'value not found in web source',
        'row excluded by step filter',
        'target key empty',
    ):
        while (
            rows_by_cause[cause] and len(picked_rows) < CHECK_EXAMPLE_ROW_COUNT
        ):
            picked_rows.append(rows_by_cause[cause].pop(0))

    still_missing_examples = []
    for row, from_tested_keys in picked_rows:
        # a tested key's target values next to what the web found, as the
        # other examples show them
        if from_tested_keys:
            example = _build_web_lookup_example(
                tested_row=row,
                key_columns=key_columns,
                target_columns=target_columns,
                parent_steps=parent_steps,
            )
        # a target row the step never looks up, with its key and target
        # values, and its filter values when the filter excludes it, so the
        # planner agent sees why; it has no web value or URL
        else:
            excluded_by_filter = (
                'row excluded by step filter'
                in _read_row_causes(
                    row=row, target_columns=target_columns
                ).values()
            )
            shown_columns = [
                *key_columns,
                *(filter_columns if excluded_by_filter else []),
                *target_columns,
            ]
            web_values = {}
            for column in target_columns:
                web_values[column] = None
                web_values[f'{column}_url'] = None
            example = {
                'target': {column: row[column] for column in shown_columns},
                'web': web_values,
            }
        # this row's causes, read from its __cause_<column> columns and
        # added to this row's example by target column name, e.g. {"target":
        # {"model_slug": ...}, ..., "cause": {"context_window_tokens": "value
        # not found in web source"}}
        example['cause'] = _read_row_causes(
            row=row, target_columns=target_columns
        )
        still_missing_examples.append(example)
    return filled_examples, known_examples, still_missing_examples


@tool
def check_web_lookup_step(
    step_id: str,
    depends_on: list[str],
    target_columns: list[str],
    key_columns: list[str],
    source_type: SourceType,
    request_template: str,
    extract_instructions: dict[str, str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    rows_covered: Optional[dict[str, list[Any]]] = None,
    plan_context: Annotated[Optional[dict], InjectedToolArg] = None,
) -> str:
    """Tests a web_lookup step you are considering, by looking up some of
    its keys on the web the way the step would. Use the result to decide
    whether the step goes into your plan, and to see which missing values
    remain after it.

    How many keys it looks up depends on the request. A request with a key
    column in braces sends one request per key, so the check looks up a
    random sample of up to 8 keys with a missing value and up to 8 keys
    with a known value per target column. A request without braces is one
    page for every key, so the check reads up to 50 keys of each kind from
    it. Known values are hidden when they are looked up, and each value
    found is compared with the known value. From the share of tested keys
    that got a value, it estimates how many missing cells the step would
    fill.

    You must call it for every web_lookup step, with its columns and web
    lookup spec as you will write them in the plan. Only a step whose
    result is passed goes into your plan. A step passes only when enough
    tested keys get a value and the values found for known keys agree.
    Each call sends real web requests, so call it only for a step you are
    ready to write. Find and compare candidate sources with your other
    tools first. The summary says what the check found, and the action
    says what to do next.

    Args:
        step_id: The step's id as you write it in the plan, e.g. "step_2".
        depends_on: The ids of the steps this step waits for, as you write
            them in the plan, e.g. ["step_1"], or [] when it waits for none.
        target_columns: The target columns the step fills, e.g.
            ["arrival_city"], or several that the same request finds, e.g.
            ["arrival_city", "arrival_country"].
        key_columns: The key columns, as in the step's web lookup spec.
        source_type: "api", "page" or "search", as in the spec.
        request_template: The search query or URL with key columns in
            braces, as in the spec.
        extract_instructions: One instruction per target column, as in the
            spec.
        rows_covered: The filter on the rows the step looks up, as in the
            spec, or left out to look up every row.

    Returns:
        JSON with
        - result: "passed" when the step can go into your plan, "failed"
          when it cannot.
        - estimated_confidence: for a passed result only. How likely the
          values the step fills are right, from 0.0 to 1.0. The more known
          values were compared, the higher it can get. 7 of 7 agreeing give
          0.64, and 100 of 100 give 0.96. So a low value with few known
          values is fine, and a low value with many known values, some
          disagreeing with what this step would fill in, means you should
          check whether the step can be improved.
        - summary: what the check found, in sections: the subset of rows
          the step looks up when rows_covered limits them, per target
          column how many tested missing keys got a value and how many
          known values agree, the number of requests and the step's
          estimated cost, and the sites most found values came from.
        - action: what to do next.
        - columns: for each target column the counts the summary is built
          from: missing and filled cells, empty cells by cause, and how
          many keys were looked up, got a value and agreed. When only a
          sample was tested, filled and the causes "no web page returned"
          and "value not found in web source" are estimates based on the
          tested keys, the other counts are exact, and estimated is true.
          E.g. {"column": "arrival_city", "missing": 150, "filled": 110,
          "cells_not_filled_count": 40, "causes": {"row excluded by step
          filter": 7, "value not found in web source": 33},
          "known_values_to_look_up": 20, "known_values_tested": 8,
          "known_compared": 7, "known_agreeing": 6,
          "missing_values_to_look_up": 120, "missing_values_tested": 8,
          "missing_values_found": 6, "estimated": true}.
          If you list steps in depends_on, missing excludes the cells those
          parent steps fill. filled_using_parent_values holds the count of
          missing values this step can fill only after the parent steps
          have filled their values. When it is above 0, estimated is true,
          since the check counts these cells before the parent's values
          exist and this count holds only if the parent delivers them.
        - example_filled_rows: up to 5 tested keys with a missing value
          that the web found, each showing the target's values next to the
          web's, e.g. {"target": {"arrival_airport_code": "LIS",
          "arrival_city": null}, "web": {"arrival_city": "Lisbon",
          "arrival_city_url": "https://airports.example.com/LIS"}}. A key a
          parent step fills shows "<filled by step_1>" in target, and its
          web value and URL "<filled once step_1 fills
          arrival_airport_code>".
        - example_known_rows: up to 5 tested keys with a known value that
          the web found, the disagreeing ones first.
        - example_still_missing_rows: up to 5 rows the step leaves empty,
          both rows rows_covered leaves out and rows the step cannot fill,
          with at least one row for each cause this check found, e.g.
          {"target": {"arrival_airport_code": "OPO", "arrival_city":
          null}, "web": {"arrival_city": null, "arrival_city_url": null},
          "cause": {"arrival_city": "value not found in web source"}}.
        - passing_checks_so_far: the steps that passed their checks so far,
          this one included when it passed, one entry per step, e.g.
          {"step_id": "step_1", "strategy": "target_lookup", "depends_on":
          [], "target_columns": ["city"], "key_columns": ["office_id"],
          "filled": 12, "missing": 14, "estimated_confidence": 0.71}. When
          you change a step that passed and it passes again, the steps
          that depend on it leave this list until you check them again.
        - still_missing: per column the dataset's missing values minus
          those the steps in passing_checks_so_far fill, this one included
          when it passed, e.g. {"city": 2, "phone": 9, "country": 14}, or
          {} when none are left. A column's count is an estimate when any
          listed step filling it is estimated.
        Returns one sentence naming the problem instead when an argument is
        not valid.
    """
    rows_covered = rows_covered or {}

    # --- Validate the arguments ---
    args_error = _validate_check_web_lookup_step_args(
        target_lf,
        target_columns,
        key_columns,
        request_template,
        extract_instructions,
        rows_covered,
    )
    if args_error:
        return args_error

    # --- Read what the parent steps fill ---
    # a sentence when a parent has no passing check, else per column the
    # ids of the rows the parents fill, e.g. {"model_slug": Series([3])},
    # the parent step_ids that fill it, and the columns whose parent fills
    # are estimated
    parent_error, parent_fills, parent_steps, estimated_columns = (
        _read_parent_fills(plan_context, step_id, depends_on)
    )
    if parent_error:
        return parent_error

    # TODO: a rows_covered filter column a parent fills is read as it is
    # now, e.g. an empty `provider` a parent fills with "Anthropic" counts
    # as outside {"provider": ["Anthropic"]}, so fills are undercounted

    # the target with a boolean helper column __parent_filled_<column> per
    # key and target column, True in the rows where a parent step fills
    # that column and False otherwise
    parent_filled_lf = _mark_parent_fills(
        target_lf, parent_fills, [*key_columns, *target_columns]
    )

    # --- Price the full step ---
    keys_df = _group_target_by_web_key(
        parent_filled_lf, target_columns, key_columns, rows_covered
    )
    # the distinct requests the step sends, one per distinct value of the
    # request's brace columns among keys with a missing value, or one for
    # a request without braces
    request_count = _count_web_requests(
        keys_df, target_columns, request_template
    )
    # a search pays the search provider per request, and every request
    # pays one extract call to read its pages
    search_cost_usd = (
        SEARCH_COST_PER_REQUEST_USD if source_type == 'search' else 0.0
    )
    cost_usd = request_count * (search_cost_usd + EXTRACT_COST_PER_REQUEST_USD)

    # --- Look up the test keys on the web ---
    missing_keys_df, known_keys_df = _pick_web_test_keys(
        keys_df, target_columns, request_template
    )
    # fetches the test keys' pages and extracts their values, giving one
    # frame per kind of test key with each key's found value and URL per
    # column
    missing_found_lf, known_found_lf = _look_up_web_test_keys(
        missing_keys_df,
        known_keys_df,
        key_columns,
        target_columns,
        source_type,
        request_template,
        extract_instructions,
    )
    # the web requests already ran; collecting runs the joins behind these
    # frames once, since the counts and the example picks count and pick
    # their rows column by column
    missing_found_df = missing_found_lf.collect()
    known_found_df = known_found_lf.collect()

    # --- Count, judge and pick examples ---
    # per column the filled and empty cells and the tested keys' results,
    # per site how many found values came from it, and per column the row
    # ids of the cells this step counts as filled, and per column the causes
    # that need no request
    column_results, sources, filled_row_ids, exact_cause_exprs = (
        _count_web_lookup_results(
            parent_filled_lf,
            target_columns,
            key_columns,
            rows_covered,
            keys_df,
            missing_found_df,
            known_found_df,
        )
    )
    # adds "estimated": True to the counts dict of each column whose count
    # rests on a parent's estimated fills, in the column or a key column;
    # the planner agent gets the flag in `columns`, the record below too
    _mark_estimated_columns(
        column_results,
        estimated_columns,
        # per target column the columns the step uses to fill it. A web
        # lookup finds every target column by the same key, so each gets all
        # key columns, e.g. {"context_window_tokens": ["model_slug"]}
        input_columns={column: key_columns for column in target_columns},
    )
    # the notes for a passed step on unverified columns and on many
    # requests or a high cost, or "" when none applies
    notes = _write_web_lookup_notes(
        column_results, request_template, request_count, cost_usd
    )
    result, action = _judge_step_check(
        column_results=column_results,
        strategy='web_lookup',
        request_template=request_template,
        notes=notes,
        parent_steps=parent_steps,
    )
    # up to 5 tested missing keys the web found a value for, up to 5 tested
    # known keys with their found values, and up to 5 rows the step leaves
    # empty, as {"target", "web"} dicts, the last with "cause" too
    filled_examples, known_examples, still_missing_examples = (
        _pick_web_lookup_examples(
            keys_df=keys_df,
            missing_found_df=missing_found_df,
            known_found_df=known_found_df,
            key_columns=key_columns,
            target_columns=target_columns,
            target_schema=target_lf.collect_schema(),
            parent_steps=parent_steps,
            target_lf=parent_filled_lf,
            rows_covered=rows_covered,
            exact_cause_exprs=exact_cause_exprs,
        )
    )

    # --- Write the summary ---
    # the target's rows, and those the filter selects, for its first
    # section; without a filter every row is looked up
    target_row_count = target_lf.select(pl.len()).collect().item()
    covered_row_count = target_row_count
    if rows_covered:
        covered_row_count = (
            target_lf.filter(
                pl.all_horizontal(
                    pl.col(filter_column).is_in(filter_values)
                    for filter_column, filter_values in rows_covered.items()
                )
            )
            .select(pl.len())
            .collect()
            .item()
        )
    summary = _write_web_lookup_summary(
        column_results,
        sources,
        rows_covered,
        target_row_count,
        covered_row_count,
        request_template,
        request_count,
        cost_usd,
        depends_on,
    )

    # --- Build the reply and record the check ---
    check_output: dict[str, Any] = {'result': result}
    # the confidence the plan enrichment sets for the step, shown to the
    # planner only for a passed result, since a failed step cannot be planned
    if result == 'passed':
        check_output['estimated_confidence'] = compute_check_confidence(
            column_results, use_rare_match_rule=False
        )
    check_output['summary'] = summary
    check_output['action'] = action
    check_output['columns'] = column_results
    check_output['example_filled_rows'] = filled_examples
    check_output['example_known_rows'] = known_examples
    check_output['example_still_missing_rows'] = still_missing_examples
    # record the call with its step id, parents, args, result and filled row
    # ids, so the plan validators can match the planned step to it and the
    # checks of later steps know which cells it fills
    _record_check_result(
        plan_context,
        tool_name='check_web_lookup_step',
        step_id=step_id,
        depends_on=depends_on,
        strategy='web_lookup',
        args={
            'target_columns': target_columns,
            'key_columns': key_columns,
            'source_type': source_type,
            'request_template': request_template,
            'extract_instructions': extract_instructions,
            'rows_covered': rows_covered,
        },
        check_output=check_output,
        rows_lf=target_lf,
        # per target column, the rows of the cells the count above counts as
        # filled, so the record holds as many cells as filled
        is_filled_exprs={
            # True in a row whose id is among the counted ids. implode packs
            # the ids into one list, e.g. [3, 9], and is_in checks each row's
            # id against that list
            column: pl.col('solantis_idx').is_in(row_ids.implode())
            for column, row_ids in filled_row_ids.items()
        },
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)


def _find_formula_problems(
    target_columns: list[str],
    formulas: dict[str, str],
    dataset_columns: Optional[list[str]],
) -> list[str]:
    """Find what is wrong with a target compute step's formulas.

    Used by the plan validator and by check_target_compute_step, so the
    planner gets the same sentence for a formula in either place.

    Args:
        target_columns: The step's target columns, e.g. ["bmi"].
        formulas: One SQL expression per target column, e.g. {"bmi":
            "weight_kg / (height_m * height_m)"}.
        dataset_columns: The target dataset's columns, or None to skip the
            check that a formula reads only columns of the dataset.

    Returns:
        One sentence per problem, or an empty list when every formula is
        valid, e.g. ["the formula for 'bmi' reads 'bmi', the column it
        fills. Compute it from other columns of the same row."].
    """
    # the formulas' keys are the columns they fill, compared as sets with
    # target_columns, so the order of the columns does not matter
    if set(formulas) != set(target_columns):
        return [
            'formulas holds one formula for each column in target_columns, '
            f'keyed by the column name. target_columns is '
            f'{sorted(target_columns)}, but formulas has keys '
            f'{sorted(formulas)}.'
        ]

    problems = []
    for target_column, formula_sql in formulas.items():
        try:
            # the columns the formula reads, e.g. ["weight_kg", "height_m"]
            formula_columns = pl.sql_expr(formula_sql).meta.root_names()
        except pl.exceptions.PolarsError as error:
            problems.append(
                f'the formula for {target_column!r} is not a valid SQL '
                f'expression. The parser says {str(error).splitlines()[0]}'
            )
            continue
        if not formula_columns:
            problems.append(
                f'the formula for {target_column!r} reads no column. Compute '
                'it from other columns of the same row.'
            )
        if dataset_columns is not None:
            unknown_columns = [
                column
                for column in formula_columns
                if column not in dataset_columns
            ]
            if unknown_columns:
                problems.append(
                    f'the formula for {target_column!r} reads '
                    f'{unknown_columns}, which are not in the target dataset. '
                    f'The dataset has the columns {dataset_columns}.'
                )
        # a formula reading its own column computes from the very value it
        # is meant to fill
        if target_column in formula_columns:
            problems.append(
                f'the formula for {target_column!r} reads {target_column!r}, '
                'the column it fills. Compute it from other columns of the '
                'same row.'
            )
        # a formula reading another column this step fills would read it
        # before the step fills it, so that formula belongs in a later step
        other_step_columns_read = [
            column
            for column in formula_columns
            if column in target_columns and column != target_column
        ]
        if other_step_columns_read:
            problems.append(
                f'the formula for {target_column!r} reads '
                f'{other_step_columns_read}, which this step also fills. '
                f'Compute {target_column!r} from other columns where you can. '
                f'When it needs {other_step_columns_read}, split them into two '
                f'steps. The first computes {other_step_columns_read}, and the '
                f'second computes {target_column!r} with the first in '
                'depends_on.'
            )
    return problems


def _build_has_value_check(
    value_expr: pl.Expr, value_dtype: pl.DataType
) -> pl.Expr:
    """Build an expression that is True for each row whose value is real.

    What counts as no value depends on the type. A null never is a value,
    blank text is a missing cell, and a NaN or an infinity is no number.

    Args:
        value_expr: A column or a formula, e.g. pl.col("unit_price") or
            pl.sql_expr("unit_price * quantity").
        value_dtype: Its type, e.g. pl.Float64.

    Returns:
        A True or False expression per row, e.g. False for null, "" and
        "  " in a text column, and for NaN and inf in a Float64 one.
    """
    has_value = value_expr.is_not_null()
    if value_dtype == pl.String:
        # blank text, e.g. "" or "  ", fills nothing, the same as a null
        has_value = has_value & (value_expr.str.strip_chars() != '')
    elif value_dtype.is_float():
        # a NaN or an infinity, e.g. from a division by zero, is no number;
        # is_finite is False for both
        has_value = has_value & value_expr.is_finite()
    # a null compared above gives null, which fill_null turns into False
    return has_value.fill_null(False)


def _build_formula_value_check(
    target_lf: pl.LazyFrame, formula_expr: pl.Expr
) -> pl.Expr:
    """Build the expression that is True in a row where a formula gives a
    value, so where every input column has a value and the result is one.

    Args:
        target_lf: The target dataset, for the column types.
        formula_expr: The formula, e.g. pl.sql_expr("unit_price *
            quantity").

    Returns:
        The expression, False in a row with an empty input or a result
        that is no value, such as a division by zero.
    """
    target_schema = target_lf.collect_schema()
    # True in a row where every column the formula reads holds a value,
    # e.g. both unit_price and quantity for "unit_price * quantity"
    inputs_have_values = pl.all_horizontal(
        _build_has_value_check(pl.col(name), target_schema[name])
        for name in dict.fromkeys(formula_expr.meta.root_names())
    )
    # the type of the formula's result, read from the query plan without
    # computing any value
    formula_dtype = target_lf.select(formula_expr).collect_schema().dtypes()[0]
    return inputs_have_values & _build_has_value_check(
        formula_expr, formula_dtype
    )


def _validate_check_target_compute_step_args(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
) -> Optional[str]:
    """Validate the arguments of a check_target_compute_step call against
    the data.

    Args:
        target_lf: The target dataset.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.

    Returns:
        The problems in one reply, e.g. "the formula for 'market_value'
        reads ['price'], which are not in the target dataset. ...", or None
        when the arguments fit the data.
    """
    if not target_columns:
        return 'target_columns needs at least one column.'
    target_names = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    for name in target_columns:
        if name not in target_names:
            return (
                f'Unknown target column {name!r}. The target has the columns '
                f'{target_names}.'
            )
    # the same formula checks the plan validator runs, so a formula gets the
    # same sentence here and in the plan. A list of sentences, one per
    # problem, e.g. ["the formula for 'x' reads no column. ..."], or []
    problems = _find_formula_problems(
        target_columns=target_columns,
        formulas=formulas,
        dataset_columns=target_names,
    )
    if problems:
        return ' '.join(problems)
    # a step whose columns hold no missing value has nothing to fill
    missing_count = (
        target_lf.select(
            pl.sum_horizontal(pl.col(target_columns).is_null().sum())
        )
        .collect()
        .item()
    )
    if missing_count == 0:
        return (
            f'No column in {target_columns} misses a value, so this step has '
            'nothing to fill.'
        )
    return None


def _count_target_compute_results(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, pl.Expr], dict[str, pl.Expr]]:
    """Count what a target compute step would fill, per column.

    Exact over every row of the target. Each missing cell is filled, or
    gets the first cause that applies, so filled and the causes add up to
    the column's missing cells. A cell the step's parents fill is not
    missing, and an input cell they fill counts as having a value.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag for every target and input column, from
            `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.

    Returns:
        Per target column its counts, with the causes and the empty inputs
        only when any. filled_using_parent_values and estimated are there only
        when some filled cells have an input a parent fills, which the
        formula cannot run on yet, so the count is an upper bound. Example:
            [{"column": "market_value", "missing": 5, "filled": 2,
              "filled_using_parent_values": 2, "cells_not_filled_count": 3,
              "causes": {"formula input empty": 3},
              "known_compared": 7, "known_agreeing": 7,
              "formula": "unit_price * quantity",
              "empty_inputs": {"unit_price": 2, "quantity": 1},
              "estimated": True}]
        And per target column the expression this function counts the
        cells the step fills with, True in a row where it fills the cell,
        for the check's record, e.g. {"market_value": <expression>}.
        And per target column the expression that gives the cause of each
        missing cell the step leaves empty, null in every other row, for
        the still-missing examples, e.g. {"market_value": <expression>}.

    Raises:
        polars.exceptions.PolarsError: When a formula cannot run on the
            data, e.g. one that multiplies text.
    """
    target_schema = target_lf.collect_schema()
    column_results = []
    is_filled_exprs = {}
    cause_exprs = {}
    for target_column in target_columns:
        formula_sql = formulas[target_column]
        formula_expr = pl.sql_expr(formula_sql)
        # the columns the formula reads, each once, e.g. ["unit_price",
        # "quantity"]
        input_columns = list(dict.fromkeys(formula_expr.meta.root_names()))
        # per input, True where it holds a value to compute with, or where a
        # parent step fills it
        input_has_value = {
            name: _build_has_value_check(pl.col(name), target_schema[name])
            | pl.col(f'__parent_filled_{name}')
            for name in input_columns
        }
        all_inputs_have_values = pl.all_horizontal(input_has_value.values())
        # True where an input's value comes from a parent, which does not
        # exist yet, so the formula cannot run on that row
        input_from_parent = pl.any_horizontal(
            pl.col(f'__parent_filled_{name}') for name in input_columns
        )
        # the type of the formula's result, read from the query plan
        # without computing any value, e.g. Float64 for unit_price * quantity
        formula_result_dtype = (
            target_lf.select(formula_expr).collect_schema().dtypes()[0]
        )
        # True in each row where the formula's result is a real value, e.g.
        # False where it divides by a quantity of 0
        formula_has_value = _build_has_value_check(
            formula_expr, formula_result_dtype
        )

        # each missing cell is filled or gets one cause, in this order. A cell
        # a parent fills is not missing for this step
        is_missing = pl.col(target_column).is_null() & ~pl.col(
            f'__parent_filled_{target_column}'
        )
        is_input_empty = is_missing & ~all_inputs_have_values
        # filled with an input a parent fills, an upper bound, since the
        # parent may fill fewer cells than its check claims once it runs
        is_filled_using_parent_values = (
            is_missing & all_inputs_have_values & input_from_parent
        )
        gives_no_value = (
            is_missing
            & all_inputs_have_values
            & ~input_from_parent
            & ~formula_has_value
        )
        is_filled = (
            is_missing
            & all_inputs_have_values
            & (input_from_parent | formula_has_value)
        )
        is_filled_exprs[target_column] = is_filled
        # the cause of a missing cell the step leaves empty, null elsewhere,
        # from the same two conditions the causes are counted with
        cause_exprs[target_column] = (
            pl.when(is_input_empty)
            .then(pl.lit('formula input empty'))
            .when(gives_no_value)
            .then(pl.lit('formula gives no value'))
        )
        # a known value is compared where the formula gives a value for it.
        # formula_has_value runs on the row's real values, so a row with an
        # input only a parent fills is never compared
        is_compared = (
            pl.col(target_column).is_not_null()
            & all_inputs_have_values
            & formula_has_value
        )
        # every count in one pass, e.g. {"missing": 5, "filled": 2, ...,
        # "__empty_unit_price": 2}
        counts = (
            target_lf.select(
                is_missing.sum().alias('missing'),
                is_filled.sum().alias('filled'),
                is_filled_using_parent_values.sum().alias(
                    'filled_using_parent_values'
                ),
                is_input_empty.sum().alias('formula input empty'),
                gives_no_value.sum().alias('formula gives no value'),
                is_compared.sum().alias('compared'),
                # for each column the formula reads, how many missing cells
                # have that column empty, as counts entries, e.g.
                # {"__empty_unit_price": 2, "__empty_quantity": 1}
                *[
                    (is_missing & ~has_value).sum().alias(f'__empty_{name}')
                    for name, has_value in input_has_value.items()
                ],
            )
            .collect()
            .row(0, named=True)
        )
        # the known values the formula reproduces, numbers at the column's
        # usual decimals and text exactly, the same comparison as the
        # other check tools; no compared row leaves nothing to agree
        agreeing_count = 0
        if counts['compared']:
            compared_lf = target_lf.filter(is_compared)
            # True in each compared row where the formula's value matches
            # the known one, summed below into the agreeing count
            agrees = _build_match_check(
                compared_lf, target_column, formula_expr
            )
            agreeing_count = compared_lf.select(agrees.sum()).collect().item()

        result: dict[str, Any] = {
            'column': target_column,
            'missing': counts['missing'],
            'filled': counts['filled'],
        }
        if counts['filled_using_parent_values']:
            result['filled_using_parent_values'] = counts[
                'filled_using_parent_values'
            ]
        result['cells_not_filled_count'] = counts['missing'] - counts['filled']
        # the column's count per cause, only the causes some cells have,
        # e.g. {"formula input empty": 3}
        causes = {
            cause: counts[cause]
            for cause in COMPUTE_NOT_FILLED_CAUSES
            if counts[cause]
        }
        if causes:
            result['causes'] = causes
        result['known_compared'] = counts['compared']
        result['known_agreeing'] = agreeing_count
        result['formula'] = formula_sql
        # per input, the missing cells where it is empty, for the summary
        empty_inputs = {
            name: counts[f'__empty_{name}']
            for name in input_columns
            if counts[f'__empty_{name}']
        }
        if empty_inputs:
            result['empty_inputs'] = empty_inputs
        # cells filled with an input a parent fills make the count an upper
        # bound, which the plan shows as "up to"
        if counts['filled_using_parent_values']:
            result['estimated'] = True
        column_results.append(result)
    return column_results, is_filled_exprs, cause_exprs


def _write_target_compute_summary(
    column_results: list[dict[str, Any]], depends_on: list[str]
) -> str:
    """Write what check_target_compute_step found, one line per target
    column.

    Args:
        column_results: The counts per target column, as
            `_count_target_compute_results` returns them.
        depends_on: The step's parents, named where a count depends on
            their fills, e.g. ["step_1", "step_2"], or [] without parents.

    Returns:
        The summary, e.g.
        "`market_value` = `unit_price * quantity`: 0 of 5 missing values
        would be filled. 5 left empty: formula input empty (`unit_price` empty
        in 2, `quantity` empty in 3). Known values: 7 of 7 agree.", or for
        a count that depends on parents "... up to 5 of 5 missing values
        would be filled; 5 depend on values that step_1 and step_2 fill.
        ..."
    """
    summary_lines = []
    for column_result in column_results:
        causes = column_result.get('causes', {})
        cause_texts = []
        input_empty_count = causes.get('formula input empty', 0)
        if input_empty_count:
            # which inputs are empty, with their counts, e.g. "`unit_price`
            # empty in 2, `quantity` empty in 3"; one cell can lack several
            # inputs, so these can add up to more than the cause's count
            inputs_text = ', '.join(
                f'`{name}` empty in {count:,}'
                for name, count in column_result.get('empty_inputs', {}).items()
            )
            cause_texts.append(
                f' {input_empty_count:,} left empty: formula input empty '
                f'({inputs_text}).'
            )
        no_value_count = causes.get('formula gives no value', 0)
        if no_value_count:
            cause_texts.append(
                f' {no_value_count:,} left empty: formula gives no value.'
            )
        # one line per column, with "up to 5 of 5 ...; 5 depend on values
        # that step_1 and step_2 fill" when parents fill some inputs
        summary_lines.append(
            f'`{column_result["column"]}` = `{column_result["formula"]}`: '
            f'{_write_fill_count_text(column_result, depends_on)}.'
            f'{"".join(cause_texts)} '
            f'{_write_known_values_text(column_result, "formula")}'
        )
    return '\n'.join(summary_lines)


def _build_target_compute_example(
    picked_row: dict[str, Any],
    formula_inputs: dict[str, list[str]],
    parent_steps: dict[str, list[str]],
) -> dict[str, dict[str, Any]]:
    """Build one example row of a target compute step for the planner.

    Args:
        picked_row: A row of the target, as `_pick_target_compute_examples`
            reads it, with per target column the formula's value in
            `__computed_<column>`, and the `__parent_filled_<column>` and
            `__filled_once_parents_<column>` flags it adds.
        formula_inputs: Per target column the columns its formula reads,
            e.g. {"market_value": ["unit_price", "quantity"]}.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"unit_price": ["step_1"]}.

    Returns:
        The row's inputs and target values, and per target column what its
        formula computes, null where it computes nothing, e.g.
        {"target": {"unit_price": 181.6, "quantity": 500.0,
        "market_value": None}, "computed": {"market_value": 90800.1}}. A
        cell a parent fills shows "<filled by step_1>" in target, and a
        value this step computes from it "<filled once step_1 fills
        unit_price>" in computed.
    """
    # per column a parent fills, the text its cells show, e.g. {"unit_price":
    # "<filled by step_1>"}, or "<filled by step_1 or step_2>" for two
    parent_markers = {
        column: f'<filled by {" or ".join(step_ids)}>'
        for column, step_ids in parent_steps.items()
    }
    # the columns the formulas read, each once, then the target columns,
    # e.g. ["unit_price", "quantity", "market_value"]
    shown_columns = []
    for column_inputs in formula_inputs.values():
        for input_column in column_inputs:
            if input_column not in shown_columns:
                shown_columns.append(input_column)
    shown_columns += list(formula_inputs)
    # each column's value in the row, or the parent's marker where a parent
    # fills the cell
    target_values = {
        column: (
            parent_markers[column]
            if picked_row[f'__parent_filled_{column}']
            else picked_row[column]
        )
        for column in shown_columns
    }
    computed_values = {}
    for target_column, column_inputs in formula_inputs.items():
        # the formula computes a value now
        if picked_row[f'__computed_{target_column}'] is not None:
            computed_values[target_column] = picked_row[
                f'__computed_{target_column}'
            ]
        # the formula computes it once the parents fill its inputs, e.g.
        # "<filled once step_1 fills unit_price and step_2 fills quantity>"
        elif picked_row[f'__filled_once_parents_{target_column}']:
            waits_for_text = ' and '.join(
                f'{" or ".join(parent_steps[input_column])} fills '
                f'{input_column}'
                for input_column in column_inputs
                if picked_row[f'__parent_filled_{input_column}']
            )
            computed_values[target_column] = f'<filled once {waits_for_text}>'
        # the formula gives no value in this row
        else:
            computed_values[target_column] = None
    return {'target': target_values, 'computed': computed_values}


def _pick_target_compute_examples(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
    parent_steps: dict[str, list[str]],
    cause_exprs: dict[str, pl.Expr],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick example rows of a target compute step for the planner.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per target and formula input column, from
            `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"unit_price": ["step_1"]}.
        cause_exprs: Per target column the expression that gives the cause
            of each missing cell the step leaves empty, null elsewhere, as
            `_count_target_compute_results` returns it.

    Returns:
        Up to 5 rows where a formula fills a missing value, those it
        computes now first, then those that need a parent's value first,
        each as `_build_target_compute_example` builds it. And up to
        5 rows where a formula computes a known value, those that disagree
        first, each as `_build_target_compute_example` builds it. And up
        to 5 rows the step leaves empty, built the same way with the cause
        per target column after the values.
    """
    target_schema = target_lf.collect_schema()
    # two columns per target column: __computed_<column>, the formula's
    # value where it gives one, and __filled_once_parents_<column>, True
    # in the cells it fills once its parents fill an input
    computed_exprs = []
    # per target column the columns its formula reads, e.g.
    # {"market_value": ["unit_price", "quantity"]}
    formula_inputs: dict[str, list[str]] = {}
    for target_column in target_columns:
        formula_expr = pl.sql_expr(formulas[target_column])
        formula_inputs[target_column] = list(
            dict.fromkeys(formula_expr.meta.root_names())
        )
        # the formula's value in each row where it gives one, and null where
        # an input is empty or the result is no value
        computed_exprs.append(
            pl.when(_build_formula_value_check(target_lf, formula_expr))
            .then(formula_expr)
            .alias(f'__computed_{target_column}')
        )
        # True in a missing cell whose inputs all have a value or get one
        # from a parent, with at least one from a parent, so this step
        # fills it once the parent has run
        inputs_have_values = pl.all_horizontal(
            _build_has_value_check(
                pl.col(input_column), target_schema[input_column]
            )
            | pl.col(f'__parent_filled_{input_column}')
            for input_column in formula_inputs[target_column]
        )
        input_from_parent = pl.any_horizontal(
            pl.col(f'__parent_filled_{input_column}')
            for input_column in formula_inputs[target_column]
        )
        computed_exprs.append(
            (
                pl.col(target_column).is_null()
                & ~pl.col(f'__parent_filled_{target_column}')
                & inputs_have_values
                & input_from_parent
            ).alias(f'__filled_once_parents_{target_column}')
        )
    # the columns all formulas read, each once, e.g. ["unit_price",
    # "quantity", "cost_basis"]
    formula_input_columns = list(
        dict.fromkeys(
            input_column
            for column_inputs in formula_inputs.values()
            for input_column in column_inputs
        )
    )
    # one row per target row with its id, the input columns, the target
    # columns, their parent flags and the two columns per target column
    # from above
    computed_lf = target_lf.select(
        'solantis_idx',
        *formula_input_columns,
        *target_columns,
        *[
            f'__parent_filled_{column}'
            for column in dict.fromkeys(
                [*formula_input_columns, *target_columns]
            )
        ],
        *computed_exprs,
    )

    # per column, a row that misses the column and gets a computed value,
    # leaving out the cells a parent fills, which this step never fills
    filled_conditions = [
        pl.col(target_column).is_null()
        & ~pl.col(f'__parent_filled_{target_column}')
        & pl.col(f'__computed_{target_column}').is_not_null()
        for target_column in target_columns
    ]
    # per column, a row this step fills once its parents fill an input,
    # read from the __filled_once_parents_<column> column added above
    filled_once_parents_filled = [
        pl.col(f'__filled_once_parents_{target_column}')
        for target_column in target_columns
    ]
    # per column, a row whose known value gets a computed value, and one
    # where they differ, using the same comparison as the counts
    compared_conditions = []
    disagreeing_conditions = []
    for target_column in target_columns:
        compared = (
            pl.col(target_column).is_not_null()
            & pl.col(f'__computed_{target_column}').is_not_null()
        )
        compared_rows_lf = computed_lf.filter(compared)
        if compared_rows_lf.select(pl.len()).collect().item():
            agrees = _build_match_check(
                compared_rows_lf,
                target_column,
                pl.col(f'__computed_{target_column}'),
            )
        # no known value gets a computed value in this column, so a
        # constant False, since there are no compared rows to read the
        # decimals from
        else:
            agrees = pl.lit(False)
        compared_conditions.append(compared)
        disagreeing_conditions.append(compared & ~agrees)
    # an agreeing example disagrees in no column, so no row is in both lists
    disagrees_anywhere = pl.any_horizontal(disagreeing_conditions)
    agreeing_conditions = [
        compared & ~disagrees_anywhere for compared in compared_conditions
    ]

    # only the rows that can be an example, in random order. An example
    # shows only the input and target columns, and the computed value
    # follows from the inputs, so rows that repeat them would look the same;
    # only the first is kept
    example_rows_df = (
        computed_lf.filter(
            pl.any_horizontal(
                [
                    *filled_conditions,
                    *filled_once_parents_filled,
                    *compared_conditions,
                ]
            )
        )
        .unique(
            subset=[*formula_input_columns, *target_columns],
            keep='first',
            maintain_order=True,
        )
        .collect()
        .sample(fraction=1.0, shuffle=True)
    )
    # up to five rows where the formula computes the missing value now,
    # taking the target columns in turn so each filled column shows, each a
    # dict of the row with its computed columns
    filled_rows = _pick_rows_column_by_column(
        example_rows_df, filled_conditions, CHECK_EXAMPLE_ROW_COUNT
    )
    picked_ids = [row['solantis_idx'] for row in filled_rows]
    # rows that wait for a parent's value show no computed value, so they
    # only fill up the five when too few rows compute now, which still
    # beats showing no example at all
    filled_rows += _pick_rows_column_by_column(
        example_rows_df.filter(~pl.col('solantis_idx').is_in(picked_ids)),
        filled_once_parents_filled,
        CHECK_EXAMPLE_ROW_COUNT - len(filled_rows),
    )
    # up to three rows where a formula disagrees with the known value first,
    # so a failed column shows its evidence, then agreeing rows up to five
    # in all, the same dicts
    disagreeing_rows = _pick_rows_column_by_column(
        example_rows_df, disagreeing_conditions, MAX_DISAGREEING_EXAMPLE_ROWS
    )
    agreeing_rows = _pick_rows_column_by_column(
        example_rows_df,
        agreeing_conditions,
        CHECK_EXAMPLE_ROW_COUNT - len(disagreeing_rows),
    )
    # each picked row becomes one {"target", "computed"} dict, the inputs
    # and target values next to what the formulas compute
    filled_examples = [
        _build_target_compute_example(row, formula_inputs, parent_steps)
        for row in filled_rows
    ]
    known_examples = [
        _build_target_compute_example(row, formula_inputs, parent_steps)
        for row in disagreeing_rows + agreeing_rows
    ]

    # --- Rows the step leaves empty ---
    # the computed rows with one column per target column that holds the
    # cause where the step leaves the cell empty, e.g.
    # "__cause_market_value" holds "formula input empty", null elsewhere
    rows_with_causes_lf = computed_lf.with_columns(
        cause_expr.alias(f'__cause_{column}')
        for column, cause_expr in cause_exprs.items()
    )
    still_missing_rows = _pick_still_missing_rows(
        rows_with_causes_lf=rows_with_causes_lf,
        target_columns=target_columns,
        example_target_columns=list(
            dict.fromkeys([*formula_input_columns, *target_columns])
        ),
        key_columns=[],
        example_builder_columns=computed_lf.collect_schema().names(),
        causes=COMPUTE_NOT_FILLED_CAUSES,
    )
    still_missing_examples = []
    for row in still_missing_rows:
        # the row's inputs and target values and what the formulas compute,
        # as the other examples show them
        example = _build_target_compute_example(
            picked_row=row,
            formula_inputs=formula_inputs,
            parent_steps=parent_steps,
        )
        # this row's causes, read from its __cause_<column> columns and
        # added to this row's example by target column name, e.g. {"target":
        # {"market_value": null}, ..., "cause": {"market_value": "formula
        # input empty"}}
        example['cause'] = _read_row_causes(
            row=row, target_columns=target_columns
        )
        still_missing_examples.append(example)
    return filled_examples, known_examples, still_missing_examples


@tool
def check_target_compute_step(
    step_id: str,
    depends_on: list[str],
    target_columns: list[str],
    formulas: dict[str, str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    plan_context: Annotated[Optional[dict], InjectedToolArg] = None,
) -> str:
    """Tests a target_compute step you are considering, on the full data.
    Use the result to decide whether the step goes into your plan, and to
    see which missing values remain after it. It reads the full target
    dataset.

    A target_compute step fills a missing cell with the value of a formula
    over other columns of the same row. For each target column the check
    runs its formula on every row and counts how many missing values it
    would fill. It names the cause for each one it leaves empty. A cause is
    an input column without a value, or a formula that gives none, such as
    a division by zero. It also tests the known values. A known value is a
    cell in a target column that already holds a value, and it agrees when
    the formula gives that value for its row, numbers at the column's usual
    decimals and text exactly.

    You must call it for every target_compute step, with the step's columns
    and formulas as you would write them in the plan. Only a step whose
    result is passed goes into your plan. A step passes only when it fills
    at least one missing value and its known values agree. When a formula
    needs a value that another step fills, check that step first and name
    it in this step's depends_on. The summary says what the check found,
    and the action says what to do next.

    Args:
        step_id: The step's id as you write it in the plan, e.g. "step_2".
        depends_on: The ids of the steps this step waits for, as you write
            them in the plan, e.g. ["step_1"], or [] when it waits for none.
        target_columns: The target columns the step fills, e.g.
            ["interest_due"], or several computed in the same step, e.g.
            ["interest_due", "balance_eur"].
        formulas: One SQL expression per column in target_columns, keyed
            by the column name, e.g. {"interest_due": "principal *
            annual_rate / 12"}. An expression reads only other columns of
            the target dataset, never the column it fills and never another
            column of this step. A formula reads one row at a time, so
            aggregates over rows such as AVG or SUM are not accepted.

    Returns:
        JSON with
        - result: "passed" when the step can go into your plan unchanged,
          "failed" when it cannot.
        - estimated_confidence: for a passed result only. How likely the
          values the step fills are right, from 0.0 to 1.0. The more known
          values were compared, the higher it can get. 7 of 7 agreeing give
          0.64, and 100 of 100 give 0.96. So a low value with few known
          values is fine, and a low value with many known values, some
          disagreeing with what this step would fill in, means you should
          check whether the step can be improved.
        - summary: what the check found, one line per target column.
        - action: what to do next.
        - columns: for each target column, what its formula would fill,
          what it leaves empty and why, its known values and its empty
          inputs, if any. known_compared is the number of known values
          whose row lets the formula compute a value, and known_agreeing
          how many of those the formula gives, e.g. {"column":
          "interest_due", "missing": 40, "filled": 31,
          "cells_not_filled_count": 9, "causes": {"formula input empty":
          9}, "known_compared": 210, "known_agreeing": 210, "formula":
          "principal * annual_rate / 12", "empty_inputs": {"annual_rate":
          9}}.
          If you list steps in depends_on, missing excludes the cells those
          parent steps fill. filled_using_parent_values holds the count of
          missing values this step can fill only after the parent steps
          have filled their values. When it is above 0, estimated is true,
          since the check counts these cells before the parent's values
          exist and this count holds only if the parent delivers them.
        - example_filled_rows: up to 5 rows the step would fill, taking
          the target columns in turn.
        - example_known_rows: up to 5 rows that hold a value the formula
          computes, those where it disagrees first, if any.
        - example_still_missing_rows: up to 5 rows the step leaves empty,
          with at least one row for each cause this check found, e.g.
          {"target": {"principal": 12000.0, "annual_rate": null,
          "interest_due": null}, "computed": {"interest_due": null},
          "cause": {"interest_due": "formula input empty"}}.
        - passing_checks_so_far: the steps that passed their checks so far,
          this one included when it passed, one entry per step, e.g.
          {"step_id": "step_1", "strategy": "target_lookup", "depends_on":
          [], "target_columns": ["city"], "key_columns": ["office_id"],
          "filled": 12, "missing": 14, "estimated_confidence": 0.71}. When
          you change a step that passed and it passes again, the steps
          that depend on it leave this list until you check them again.
        - still_missing: per column the dataset's missing values minus
          those the steps in passing_checks_so_far fill, this one included
          when it passed, e.g. {"city": 2, "phone": 9, "country": 14}, or
          {} when none are left. A column's count is an estimate when any
          listed step filling it is estimated.
        Each example row shows the formulas' input columns and
        target_columns, and per target column the value its formula
        computes. In this row from example_filled_rows, the empty
        "interest_due" would get 50.0: {"target": {"principal": 12000.0,
        "annual_rate": 0.05, "interest_due": null}, "computed":
        {"interest_due": 50.0}}. A cell a parent step fills shows
        "<filled by step_1>" in target, and a value this step computes
        from it "<filled once step_1 fills annual_rate>" in computed.
        Returns one sentence naming the problem instead when a column does
        not exist, a formula is not valid, no column misses a value, or a
        formula cannot run on the data.
    """
    # --- Validate the arguments ---
    args_error = _validate_check_target_compute_step_args(
        target_lf, target_columns, formulas
    )
    if args_error:
        return args_error

    # --- Read what the parent steps fill ---
    # a sentence when a parent has no passing check, else per column the
    # ids of the rows the parents fill, e.g. {"unit_price": Series([1, 5])},
    # and the parent step_ids that fill it, e.g. {"unit_price": ["step_1"]},
    # and the columns whose parent fills are estimated
    parent_error, parent_fills, parent_steps, estimated_columns = (
        _read_parent_fills(plan_context, step_id, depends_on)
    )
    if parent_error:
        return parent_error
    # the columns the formulas read, e.g. ["unit_price", "quantity"]
    formula_input_columns = [
        name
        for formula in formulas.values()
        for name in pl.sql_expr(formula).meta.root_names()
    ]
    # the target with a boolean helper column __parent_filled_<column> per
    # target and formula input column, True in the rows where a parent step
    # fills that column and False otherwise
    parent_filled_lf = _mark_parent_fills(
        target_lf, parent_fills, [*target_columns, *formula_input_columns]
    )

    # --- Count, judge and pick examples ---
    # a formula that parses but cannot run on the data, e.g. one that
    # multiplies text, fails here, and the planner gets the engine's words
    try:
        column_results, is_filled_exprs, cause_exprs = (
            _count_target_compute_results(
                parent_filled_lf, target_columns, formulas
            )
        )
        filled_examples, known_examples, still_missing_examples = (
            _pick_target_compute_examples(
                target_lf=parent_filled_lf,
                target_columns=target_columns,
                formulas=formulas,
                parent_steps=parent_steps,
                cause_exprs=cause_exprs,
            )
        )
    except pl.exceptions.PolarsError as error:
        return (
            'A formula cannot run on the data. Polars says: '
            f'{str(error).strip()} Correct the formula and call this check '
            'again.'
        )
    # adds "estimated": True to the counts dict of each column whose count
    # rests on a parent's estimated fills, in the column or a formula input;
    # the planner agent gets the flag in `columns`, the record below too
    _mark_estimated_columns(
        column_results,
        estimated_columns,
        input_columns={
            column: pl.sql_expr(formulas[column]).meta.root_names()
            for column in target_columns
        },
    )
    result, action = _judge_step_check(
        column_results=column_results,
        strategy='target_compute',
        parent_steps=parent_steps,
    )

    # --- Build the reply and record the check ---
    check_output: dict[str, Any] = {'result': result}
    # the confidence the plan enrichment sets for the step, shown to the
    # planner only for a passed result, since a failed step cannot be planned
    if result == 'passed':
        check_output['estimated_confidence'] = compute_check_confidence(
            column_results, use_rare_match_rule=False
        )
    # one line per column with its formula and counts, the text the planner
    # reads to understand the result
    check_output['summary'] = _write_target_compute_summary(
        column_results, depends_on
    )
    check_output['action'] = action
    check_output['columns'] = column_results
    check_output['example_filled_rows'] = filled_examples
    check_output['example_known_rows'] = known_examples
    check_output['example_still_missing_rows'] = still_missing_examples
    # record the call with its step id, parents, args, result and filled row
    # ids, so the plan validators can match the planned step to it and the
    # checks of later steps know which cells it fills
    _record_check_result(
        plan_context,
        tool_name='check_target_compute_step',
        step_id=step_id,
        depends_on=depends_on,
        strategy='target_compute',
        args={'target_columns': target_columns, 'formulas': formulas},
        check_output=check_output,
        rows_lf=parent_filled_lf,
        # per target column, the condition the counts above used for the
        # cells this step fills, without the cells parent steps fill, so the
        # record holds exactly those
        is_filled_exprs=is_filled_exprs,
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)
