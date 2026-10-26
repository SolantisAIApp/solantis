"""Read-only exploration tools for the planner agent.

Target tools read the target dataset lazily, from its local parquet or,
for SQL queries on the sandbox worker, from S3. Source tools read the
local files referenced by sources_metadata lazily.
"""

import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Annotated, Literal, Optional

import polars as pl
from celery.exceptions import (
    SoftTimeLimitExceeded,
    WorkerLostError,
)
from celery.exceptions import (
    TimeoutError as CeleryTimeoutError,
)
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.constants import NUMERIC_TYPES, TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.cost_and_runtime import (
    format_cost,
    record_tavily_credits,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    _build_rle_mask,
    classify_missing_pattern,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.tasks.run_sql_query import run_sql_query
from solantis_operators import web_lookup
from solantis_operators.web_lookup.fetch import search

log = logging.getLogger('solantis.graph')

MAX_SAMPLE_ROWS = 20
MAX_VALUE_COUNTS = 20
# rows with missing values explore_missing_cells shows per call
MAX_MISSING_SAMPLE_ROWS = 25
# runs of missing rows explore_missing_cells lists, the first ones in file
# order; it always gives the full count
MAX_MISSING_SPANS = 20
# example rows count_missing_by_row_condition shows per call
CONDITION_EXAMPLE_ROWS = 3
# known and missing example rows target_compute_spot_check shows, each
COMPUTE_EXAMPLE_ROWS = 5
# share of the known values a formula must reproduce to pass its check
COMPUTE_MATCH_SHARE = 0.95
# the most decimals a computed value is compared at
MAX_COMPARE_DECIMALS = 6
# above this uniqueness ratio a column is nearly all distinct values: a
# candidate key, shown with example values instead of value counts
NEAR_UNIQUE_RATIO = 0.9
# example values shown for a near-unique column, enough to see its format
EXAMPLE_VALUE_COUNT = 5
# search results shown to the planner per find_web_sources call
WEB_SEARCH_RESULTS = 5
SQL_TOOL_TIMEOUT_S = 30  # tool-side wait; Celery task hard-kills at 35s


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _scan_source_file(uri: str) -> pl.LazyFrame:
    """Open a local source file lazily.

    Args:
        uri: Local path of a CSV or Parquet source file.

    Returns:
        A LazyFrame over the file; nothing is read until a query runs.

    Raises:
        ValueError: For a file type other than CSV or Parquet.
    """
    ext = Path(uri).suffix.lower()
    if ext == '.parquet':
        return pl.scan_parquet(uri)
    if ext == '.csv':
        return pl.scan_csv(uri, infer_schema_length=10_000)
    raise ValueError(f'Unsupported source file type: {ext}')


def _resolve_source(
    handle: str,
    sources_metadata: list[SourceMetadata],
) -> SourceMetadata:
    """Resolve a source handle to its SourceMetadata entry.

    Matches against semantic_handle first, then source_handle.
    """
    for source in sources_metadata:
        if source.semantic_handle == handle or source.source_handle == handle:
            return source
    available = [
        source.semantic_handle or source.source_handle
        for source in sources_metadata
    ]
    raise ValueError(
        f'Unknown source handle {handle!r}. Available sources: {available}'
    )


def _build_uniqueness_ratio(column: str) -> pl.Expr:
    """Build the fraction of a column's non-null values that are unique.

    Args:
        column: The column's name.

    Returns:
        An expression giving the ratio rounded to 4 decimals, 0.0 for a
        column with no non-null values, e.g. 0.0333 for 3 distinct
        cities in 90 filled rows.
    """
    non_null_count = pl.col(column).count()
    return (
        pl.when(non_null_count == 0)
        .then(0.0)
        .otherwise(pl.col(column).drop_nulls().n_unique() / non_null_count)
        .round(4)
    )


def _get_top_values_per_col(
    frame_lf: pl.LazyFrame, column: str, top_n: int
) -> list[dict]:
    """Count a column's most frequent non-null values.

    Args:
        frame_lf: The dataset to read.
        column: The column's name.
        top_n: How many values to return.

    Returns:
        The values as strings with their counts, most frequent first,
        e.g. [{"value": "Paris", "count": 30}, {"value": "Rome",
        "count": 30}].
    """
    counts_df = (
        # read only this column and leave out its missing values
        frame_lf.select(column)
        .drop_nulls()
        # one row per distinct value with how often it occurs
        .group_by(column)
        .len(name='count')
        # keep the top_n most frequent ones
        .sort('count', descending=True)
        .head(top_n)
        .collect()
    )
    return [
        {'value': str(row[column]), 'count': row['count']}
        for row in counts_df.to_dicts()
    ]


def _get_example_values_per_col(
    frame_lf: pl.LazyFrame, column: str, n_values: int
) -> list[str]:
    """Pick a few of a column's distinct non-null values to show its format.

    Args:
        frame_lf: The dataset to read.
        column: The column's name.
        n_values: How many values to return.

    Returns:
        The first distinct values in file order, as strings, e.g.
        ["ABC-0012", "ABC-0013", "ABC-0020"].
    """
    examples_df = (
        # read only this column, leave out its missing values and keep the
        # first n_values distinct ones
        frame_lf.select(column)
        .drop_nulls()
        .unique(maintain_order=True)
        .head(n_values)
        .collect()
    )
    return [str(value) for value in examples_df[column].to_list()]


def _describe_column(frame_lf: pl.LazyFrame, column: str) -> dict:
    """Compute one column's statistics in a single query.

    Args:
        frame_lf: The dataset to read.
        column: The column's name.

    Returns:
        The column's dtype, row and null counts, unique count (a null
        counts as one value), uniqueness ratio, then top values, or
        example values for a near-unique column, plus min, max and mean
        for numeric dtypes, e.g. {"column": "score", "dtype": "Float64",
        "total_rows": 120, "null_count": 12, "unique_count": 109,
        "uniqueness_ratio": 1.0, "example_values": ["1.5", ...],
        "min": 1.5, "max": 178.5, "mean": 90.0}.
    """
    dtype = frame_lf.collect_schema()[column]
    stat_exprs = [
        pl.len().alias('total_rows'),
        pl.col(column).null_count().alias('null_count'),
        pl.col(column).n_unique().alias('unique_count'),
        _build_uniqueness_ratio(column).alias('uniqueness_ratio'),
    ]
    is_numeric = dtype.base_type() in NUMERIC_TYPES
    if is_numeric:
        stat_exprs += [
            pl.col(column).min().cast(pl.Float64).alias('min'),
            pl.col(column).max().cast(pl.Float64).alias('max'),
            pl.col(column).mean().round(4).alias('mean'),
        ]
    # every statistic comes from the same single pass over the column
    stats = frame_lf.select(stat_exprs).collect().row(0, named=True)

    description = {
        'column': column,
        'dtype': str(dtype),
        'total_rows': stats['total_rows'],
        'null_count': stats['null_count'],
        'unique_count': stats['unique_count'],
        'uniqueness_ratio': stats['uniqueness_ratio'],
    }
    # a near-unique column has no meaningful most frequent values, since
    # nearly every value occurs once, so a few examples show its format
    if stats['uniqueness_ratio'] > NEAR_UNIQUE_RATIO:
        description['example_values'] = _get_example_values_per_col(
            frame_lf, column, EXAMPLE_VALUE_COUNT
        )
    else:
        description['top_values'] = _get_top_values_per_col(
            frame_lf, column, MAX_VALUE_COUNTS
        )
    if is_numeric:
        description.update(
            {
                stat_name: stats[stat_name]
                for stat_name in ('min', 'max', 'mean')
            }
        )
    return description


def _pick_random_rows(
    frame_lf: pl.LazyFrame,
    n_rows: int,
    columns: Optional[list[str]] = None,
) -> list[dict]:
    """Pick rows at random positions, different ones on each call.

    Args:
        frame_lf: The dataset to read.
        n_rows: How many rows to pick; fewer when the dataset is smaller.
        columns: The columns to return, or None for all of them.

    Returns:
        The picked rows in file order, e.g.
        [{"solantis_idx": 7, "name": "n7", "city": "Oslo"}, ...].
    """
    # count the rows without reading any values
    row_count = frame_lf.select(pl.len()).collect().item()
    # draw distinct random row positions, e.g. [3, 41, 97]
    random_row_positions = random.sample(
        range(row_count), min(n_rows, row_count)
    )
    random_rows_lf = (
        # number every row by its position in the file, keep the drawn
        # positions, then drop the numbering again
        frame_lf.with_row_index('row_position')
        .filter(pl.col('row_position').is_in(random_row_positions))
        .drop('row_position')
    )
    if columns:
        random_rows_lf = random_rows_lf.select(columns)
    return random_rows_lf.collect().to_dicts()


def _check_row_condition_sql(
    column: str, row_condition_sql: str
) -> Optional[str]:
    """Check that a row condition has no WHERE, no IS NULL of the column
    itself and no file-reading function.

    The tools put the condition after WHERE themselves.

    Args:
        column: The target column the tool works on, e.g. "price".
        row_condition_sql: The planner's row condition, e.g.
            "supplier_id IS NULL".

    Returns:
        The error for the planner, e.g. "Invalid condition: write
        row_condition_sql without WHERE, e.g. ...", or None when the
        condition has none of them.
    """
    # matches a condition that starts with WHERE, e.g. "  where price > 0"
    if re.match(r'\s*WHERE\b', row_condition_sql, re.IGNORECASE):
        return (
            'Invalid condition: write row_condition_sql without WHERE, e.g. '
            '"supplier_id IS NULL".'
        )
    # matches a Polars SQL function that reads a file, e.g.
    # "read_csv('/tmp/x.csv')" or "READ_PARQUET ('...')", but not a column
    # such as "read_count". Other runs' files sit on the same worker
    if re.search(r'\bread_\w+\s*\(', row_condition_sql, re.IGNORECASE):
        return (
            'Invalid condition: row_condition_sql cannot read files, e.g. '
            'with read_csv.'
        )
    # matches the column's own IS NULL, also quoted, e.g. for column price
    # 'price IS NULL' or '"price" is null', but not 'unit_price IS NULL'
    own_null_pattern = rf'(?<![\w"])"?{re.escape(column)}"?\s+IS\s+NULL\b'
    if re.search(own_null_pattern, row_condition_sql, re.IGNORECASE):
        return (
            f'Invalid condition: row_condition_sql contains {column} IS NULL. '
            'Pass only the condition for the rows, e.g. '
            '"supplier_id IS NULL".'
        )
    return None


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


def _judge_compute_check(
    counts: dict[str, int], column: str, formula_columns: list[str]
) -> tuple[bool, str]:
    """Decide whether a target_compute spot check passed, and say why.

    Args:
        counts: The check's counts, e.g. {"compared": 950, "reproduced":
            950, "missing": 52, "with_inputs": 41}.
        column: The column the formula computes, e.g. "market_value".
        formula_columns: The columns the formula reads, e.g. ["price",
            "quantity"].

    Returns:
        Whether the check passed, and its one-line result, e.g.
        (True, "Passed. The formula matched 950 of 950 known values
        (100.0%) and can fill 41 of 52 missing values.").
    """
    compared, reproduced = counts['compared'], counts['reproduced']
    missing, with_inputs = counts['missing'], counts['with_inputs']
    fill_text = f'can fill {with_inputs} of {missing} missing values'

    problems = []
    if compared and reproduced < COMPUTE_MATCH_SHARE * compared:
        problems.append(
            f'The formula matched {reproduced} of {compared} known values '
            f'({reproduced / compared:.1%}), and at least '
            f'{COMPUTE_MATCH_SHARE:.0%} must match. The known rows show '
            'mismatches first.'
        )
    if missing == 0:
        problems.append(f'No {column} value is missing in these rows.')
    elif with_inputs == 0:
        problems.append(
            f'None of the {missing} missing values has every column the '
            f'formula reads ({", ".join(formula_columns)}).'
        )
    if problems:
        return False, 'Failed. ' + ' '.join(problems)
    if not compared:
        return True, (
            f'Not verified. No row has a known {column} to compare with. '
            f'The formula {fill_text}; check that the computed values in '
            'missing_rows make sense.'
        )
    return True, (
        f'Passed. The formula matched {reproduced} of {compared} known '
        f'values ({reproduced / compared:.1%}) and {fill_text}.'
    )


# ---------------------------------------------------------------------------
# Target tools
# ---------------------------------------------------------------------------


@tool
def explore_target_schema(
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
) -> str:
    """Returns column names, data types, null counts, and uniqueness
    ratios (unique non-null values / total non-null values) for the
    target dataset. Use this first to understand the structure of the
    target before exploring specific columns. No arguments needed."""
    # the columns and their dtypes, read from the file's metadata
    target_schema = target_lf.collect_schema()
    column_names = [
        column for column in target_schema.names() if column != 'solantis_idx'
    ]

    # the statistics to compute, all in one query below
    stat_exprs = [pl.len().alias('n_rows')]  # the dataset's row count
    for column in column_names:
        # the column's missing values, named e.g. 'city__null_count'
        stat_exprs.append(
            pl.col(column).null_count().alias(f'{column}__null_count')
        )
        # its share of distinct values, e.g. 'city__uniqueness_ratio'
        stat_exprs.append(
            _build_uniqueness_ratio(column).alias(f'{column}__uniqueness_ratio')
        )
    # every expression reduces to one value, so the result is one row with
    # one column per column x statistic
    stats = target_lf.select(stat_exprs).collect().row(0, named=True)

    # one entry per column, e.g. {'column': 'city', 'dtype': 'String',
    # 'null_count': 30, 'uniqueness_ratio': 0.0333}
    column_stats = [
        {
            'column': column,
            'dtype': str(target_schema[column]),
            'null_count': stats[f'{column}__null_count'],
            'uniqueness_ratio': stats[f'{column}__uniqueness_ratio'],
        }
        for column in column_names
    ]
    return json.dumps(
        {
            'n_rows': stats['n_rows'],
            'n_cols': len(column_stats),
            'columns': column_stats,
        }
    )


@tool
def explore_target_rows(
    n_rows: int,
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    columns: Optional[list[str]] = None,
) -> str:
    """Returns rows picked at random from the target dataset, different
    ones on each call. Use this to see actual values and patterns in the
    data.

    Args:
        n_rows: Number of rows to return (capped at 20).
        columns: Column names to include. Returns all columns if not set.
    """
    random_rows = _pick_random_rows(
        target_lf, min(n_rows, MAX_SAMPLE_ROWS), columns
    )
    return json.dumps({'sample_rows': random_rows}, default=str)


@tool
def explore_target_column(
    column: str,
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
) -> str:
    """Returns detailed statistics for a single column in the target
    dataset: null count, unique count, uniqueness ratio, top 20 most
    frequent values, and basic numeric statistics if applicable. For a
    column where nearly every value is distinct, it shows 5 example
    values instead of the most frequent ones. Use this after
    explore_target_schema to drill into specific columns.

    Args:
        column: Exact column name from the target dataset.
    """
    # e.g. {"column": "score", "dtype": "Float64", "total_rows": 120,
    # "null_count": 12, "unique_count": 109, "uniqueness_ratio": 1.0,
    # "top_values": [{"value": "1.5", "count": 1}, ...], "min": 1.5, ...}
    return json.dumps(_describe_column(target_lf, column), default=str)


@tool
def explore_missing_cells(
    columns: list[str],
    n_rows: int,
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    missing: Literal['all', 'any'] = 'all',
) -> str:
    """Returns example rows from the full target dataset where the given
    columns are missing, and how those missing values are spread. Call this
    after reading your input and before you decide how to fill the missing
    values, to check that the idea you formed from the target dataset
    sample holds on the full data. Pass all columns with missing values for
    an overview, or single columns or groups of them to check a specific
    part of your idea. Call it again while planning a step, to check
    patterns in the rows the step can fill and decide which columns it
    can fill together.

    The example rows can show
    - Why a value is missing: the values of other columns in the example
      rows may explain why a value does not exist in the real world and
      should stay missing. For example, every order missing its ship date
      has the status cancelled, and a cancelled order is never shipped.
    - Rows that need different fill strategies: the rows missing one
      column may split into groups that each need their own fill
      strategy. For example, some customers missing their country have a
      phone number whose country code gives it, and others have only a
      city, which needs a lookup.
    - Columns missing together: columns missing in the same example rows
      may be filled in one step. For example, orders missing their
      carrier also miss their tracking number, and both come from the
      same shipping export. Or orders missing the customer's name also
      miss their email, and other orders of the same customer_id in the
      target hold both.
    - Whether a fill can work: a key or input that is present in most of
      the example rows, with values that look like what the fill needs,
      is a sign the fill is likely to work. For example, most products
      missing their price have a SKU in the same format as the SKUs in
      the supplier file. Or most listings missing their city have a
      postal code, and other rows in the target with the same postal
      code have a city.

    Args:
        columns: Exact names of the target columns to look at, e.g. all
            columns with missing values, a group you might fill together,
            or a column a fill would read from.
        n_rows: Number of rows to return (capped at 25).
        missing: "all" (default) selects rows where every given column
            is missing. "any" selects rows where at least one given
            column is missing.

    Returns:
        JSON with the number of matching rows, example rows with all
        their columns, and how the missing rows are spread over the
        dataset, for

        {"columns": ["market_value", "price_date"],
         "rows_selected": "Rows where all of these columns are missing.",
         "total_missing_rows": 89,
         "sample_missing_rows": [
           {"solantis_idx": 267, "position_id": "POS000267",
            "instrument_id": "PRIV_EQ_FUND", "asset_class": "alternative",
            "market_value": null, "price_date": null, ...},
           {"solantis_idx": 1017, ...}],
         "missingness_pattern": "multi_block",
         "missing_span_count": 11,
         "missing_spans": [[92, 94], [250, 274], [467, 469], ...]}
        rows_selected appears only when several columns are given. When
        no row matches, total_missing_rows and missing_span_count are 0,
        sample_missing_rows and missing_spans are empty, and
        missingness_pattern is left out. A string starting with "Unknown
        column" when a column is not in the target dataset.
    """
    data_columns = [
        column
        for column in target_lf.collect_schema().names()
        if column != 'solantis_idx'
    ]
    for column in columns:
        if column not in data_columns:
            return (
                f'Unknown column {column!r}. The target dataset has these '
                f'columns {data_columns}.'
            )

    # check each given column for missing cells
    null_exprs = [pl.col(column).is_null() for column in columns]
    if missing == 'all':
        # select the rows where every given column is missing
        selected_expr = pl.all_horizontal(null_exprs)
    else:
        # select the rows where at least one given column is missing
        selected_expr = pl.any_horizontal(null_exprs)
    # mark each row of the dataset as selected or not, reading only the
    # given columns
    selected_mask = target_lf.select(selected_expr.alias('selected')).collect()[
        'selected'
    ]
    # runs of selected rows as (start, end) positions, e.g. [(3, 3), (8, 9)]
    spans = _build_rle_mask(selected_mask)

    result: dict = {'columns': columns}
    if len(columns) > 1:
        result['rows_selected'] = (
            'Rows where all of these columns are missing.'
            if missing == 'all'
            else 'Rows where at least one of these columns is missing.'
        )
    result['total_missing_rows'] = sum(end - start + 1 for start, end in spans)
    result['sample_missing_rows'] = _pick_random_rows(
        target_lf.filter(selected_expr),
        min(n_rows, MAX_MISSING_SAMPLE_ROWS),
    )
    # missingness_pattern is left out of the result entirely when no row is
    # selected
    if spans:
        result['missingness_pattern'] = classify_missing_pattern(spans)
    result['missing_span_count'] = len(spans)
    result['missing_spans'] = spans[:MAX_MISSING_SPANS]
    return json.dumps(result, default=str)


@tool
def count_missing_by_row_condition(
    column: str,
    row_condition_sql: str,
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
) -> str:
    """Counts how many values of a target column are missing in the rows
    that match a SQL condition, and returns 3 of these rows as examples.
    It reads the full target dataset.

    Use it for
    - Checking that a step can fill missing values in a column: before a
      spot check or committing to a step, you must check that the
      condition for the step's rows matches rows where the column is
      missing. If it matches none, a step for these rows would fill
      nothing.
    - Counting what a step leaves empty: pass the condition for the rows
      the step cannot fill. The column, row_condition_sql and
      missing_rows_matching it returns go into the step's not_filled as
      they are, and the example rows help you write the reason.
    - Counting for dependent steps: this only applies to a step that
      depends on an earlier step. There are two cases, and in both you
      build on the condition you checked for the earlier step.
      - The earlier step fills the same column: the dependent step only
        gets the values the earlier step left empty. When step 1 fills
        price from a source and leaves it empty where supplier_id IS
        NULL, a dependent step 2 filling the rest of price works on
        "supplier_id IS NULL".
      - The earlier step fills a column this step reads: the dependent
        step cannot fill rows where that column is still empty. When
        step 1 fills country from city and leaves it empty where city IS
        NULL, a dependent step 2 filling currency from country leaves
        currency empty where "country IS NULL AND city IS NULL".

    Args:
        column: The target column whose missing values to count, e.g.
            "price".
        row_condition_sql: A SQL condition over target columns. It can
            also compare a row with other rows, or read a source by its
            handle from list_sources. Examples:
            - "category = 'furniture'"
            - "COUNT(cusip) OVER (PARTITION BY instrument_id) = 0" for
              rows whose instrument has no cusip in any row, i.e. the rows
              a lookup by instrument_id cannot fill.
            - "supplier_id IS NULL OR supplier_id NOT IN (SELECT
              supplier_id FROM catalog WHERE catalog_price IS NOT NULL)"
              for rows a join with source catalog cannot fill. NOT IN
              leaves out rows where the key is null, so add "supplier_id
              IS NULL OR" to count them too.
            The tool adds the column's own IS NULL itself. A condition
            with WHERE or with the column's own IS NULL returns an error,
            e.g. "WHERE price IS NULL AND category = 'furniture'" for
            column "price" returns an error.

    Returns:
        JSON with the counts and 3 example rows, e.g.
        {"column": "price",
         "row_condition_sql": "supplier_id IS NULL",
         "missing_rows_matching": 37,
         "total_rows_matching": 52,
         "example_missing_rows_matching": [{"solantis_idx": 88,
             "sku": "H-0091", "supplier_id": null, "price": null, ...},
             ...]}
        When missing_rows_matching is 0, read total_rows_matching. 0
        means a value in the condition does not occur in the data, e.g.
        'Furniture' where the data has 'furniture'. More than 0 means
        those rows exist but none of them miss the column.
        Returns a string starting with "Invalid condition" when the
        condition has WHERE or the column's IS NULL, reads a file, names
        an unknown column or source or cannot be parsed, and "Unknown
        column" when column is not in the target dataset.
    """
    data_columns = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    if column not in data_columns:
        return (
            f'Unknown column {column!r}. The target dataset has these '
            f'columns {data_columns}.'
        )
    # the condition must have no WHERE and no IS NULL of the column itself
    condition_error = _check_row_condition_sql(column, row_condition_sql)
    if condition_error:
        return condition_error

    try:
        # the target as table "target" and each source under the handle
        # list_sources shows, e.g. "catalog"; a source is only read when
        # the condition names it
        sql_context = pl.SQLContext(target=target_lf)
        for source in sources_metadata:
            if source.source_handle == TARGET_INTERNAL_HANDLE:
                continue
            try:
                source_lf = _scan_source_file(source.uri)
            except ValueError:
                # a source that is not a table, e.g. a JSON or PDF file
                continue
            sql_context.register(
                source.semantic_handle or source.source_handle, source_lf
            )
        # the rows the condition selects, e.g. the rows a step cannot fill
        matching_lf = sql_context.execute(
            f'SELECT * FROM target WHERE ({row_condition_sql})'
        )
        missing_expr = pl.col(column).is_null()
        # both counts in one scan
        counts = (
            matching_lf.select(
                missing_expr.sum().alias('missing'),
                pl.len().alias('total'),
            )
            .collect()
            .row(0, named=True)
        )
        example_missing_rows = (
            _pick_random_rows(
                matching_lf.filter(missing_expr), CONDITION_EXAMPLE_ROWS
            )
            if counts['missing']
            else []
        )
    except pl.exceptions.PolarsError as error:
        # the first line names the problem, e.g. an unknown column
        return f'Invalid condition: {str(error).splitlines()[0]}'

    return json.dumps(
        {
            'column': column,
            'row_condition_sql': row_condition_sql,
            'missing_rows_matching': counts['missing'],
            'total_rows_matching': counts['total'],
            'example_missing_rows_matching': example_missing_rows,
        },
        default=str,
    )


@tool
def target_compute_spot_check(
    target_column: str,
    formula_sql: str,
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    row_condition_sql: Optional[str] = None,
    columns_filled_by_earlier_steps: Optional[list[str]] = None,
) -> str:
    """Checks whether a formula using other target columns computes the
    missing values of a target column. You must call it for every step
    that uses deterministic derivation from other columns
    (target_compute), e.g. market_value from price * quantity, before
    putting the step in the plan.

    Without a row condition, the tool computes the formula for every row
    and compares it with the actual value wherever the column is known.
    With a row condition, it does the same for only the rows the
    condition selects. The check passes when at least 95% of the known
    values match and at least one missing value has every column the
    formula reads. A value matches when it agrees at the number of
    decimals the column's known values have, e.g. 2 decimals for
    1234.56. When no row has a known value to compare with, the check
    passes as not verified. Then you must check that the computed values
    in missing_rows make sense, and plan the step only if they do.

    A failed check shows what to change
    - Known values do not match: the formula is wrong or holds only for
      some rows. The known rows show mismatches first. When they share a
      value, e.g. asset_class 'cash', pass a row condition that leaves
      them out, or plan no derivation step.
    - Missing values lack inputs: the columns the formula reads are
      missing in the same rows. Plan no derivation step for these rows
      and count them as not filled with count_missing_by_row_condition.
      Only when an earlier step fills one of these columns, list it in
      columns_filled_by_earlier_steps.

    Args:
        target_column: The column the step fills, e.g. "market_value".
        formula_sql: A SQL expression using other target columns that
            computes one value per row, e.g. "price * quantity" or
            "first_name || ' ' || last_name". It must not read
            target_column.
        row_condition_sql: The SQL condition that selects the rows the
            step fills. Optional, leave it out when the step fills every
            missing value of the column. E.g. "asset_class <> 'cash'",
            written without WHERE and without target_column IS NULL. You
            must check it with count_missing_by_row_condition before
            passing it here.
        columns_filled_by_earlier_steps: Use it only when an earlier step
            in the plan fills a column the formula reads, e.g. ["price"]
            when step 1 fills price, and never otherwise, since the step
            would then claim values it cannot fill. The missing values of
            these columns count as present when counting what the
            formula can fill.

    Returns:
        JSON with passed, a one-line result, four counts and 5 example
        known and 5 example missing rows. The counts cover the rows the
        row condition selects, or all rows without one.
        known_values_compared_count counts the known values that have
        every input, known_values_reproduced_count those the formula
        reproduces, matching_missing_values_count the missing values,
        and missing_values_with_inputs_count those the formula can fill.
        Each example row holds all columns plus "computed", the value
        the formula gives for that row. A passing check, e.g.
        {"passed": true,
         "result": "Passed. The formula matched 950 of 950 known values
             (100.0%) and can fill 41 of 52 missing values.",
         "known_values_compared_count": 950,
         "known_values_reproduced_count": 950,
         "matching_missing_values_count": 52,
         "missing_values_with_inputs_count": 41,
         "known_rows": [{"solantis_idx": 4, "price": 10.5,
             "quantity": 3.0, "market_value": 31.5, "computed": 31.5},
             ...],
         "missing_rows": [...]}
        A failing check has passed false and a result like "Failed. None
        of the 89 missing values has every column the formula reads
        (price, quantity).", and its missing_rows show which input is
        missing. Returns a string starting with "Invalid" when an
        argument is invalid.
    """
    # --- check the arguments, each error names the argument and the fix
    target_schema = target_lf.collect_schema()
    data_columns = [
        name for name in target_schema.names() if name != 'solantis_idx'
    ]
    if target_column not in data_columns:
        return (
            f'Invalid target_column {target_column!r}. The target dataset '
            f'has these columns {data_columns}.'
        )
    try:
        formula_expr = pl.sql_expr(formula_sql)
    except pl.exceptions.PolarsError as error:
        # the first line names the problem, e.g. "sql parser error: ..."
        return f'Invalid formula: {str(error).splitlines()[0]}'
    # the columns the formula reads, e.g. ['price', 'quantity'] for
    # "price * quantity"
    formula_columns = formula_expr.meta.root_names()
    unknown_columns = [
        name for name in formula_columns if name not in data_columns
    ]
    # the formula reads no column at all, e.g. "42", or reads a column
    # the target dataset does not have, e.g. "price * colour"
    if not formula_columns or unknown_columns:
        return (
            f'Invalid formula: it must read columns of the target dataset '
            f'{data_columns}, and reads {formula_columns}.'
        )
    # the formula reads the column it fills, e.g. "market_value * 2"
    if target_column in formula_columns:
        return (
            f'Invalid formula: it reads {target_column}, the column it '
            'fills. Compute it from other columns only.'
        )
    filled_columns = columns_filled_by_earlier_steps or []
    # the planner listed a column the formula does not read, e.g.
    # ["asset_class"] for "price * quantity"
    not_formula_columns = [
        name for name in filled_columns if name not in formula_columns
    ]
    if not_formula_columns:
        return (
            'Invalid columns_filled_by_earlier_steps: '
            f'{not_formula_columns} are not columns the formula reads '
            f'{formula_columns}.'
        )

    # --- select the rows to check: those the condition selects, or all
    if row_condition_sql:
        condition_error = _check_row_condition_sql(
            target_column, row_condition_sql
        )
        if condition_error:
            return condition_error
        try:
            condition_expr = pl.sql_expr(row_condition_sql)
        except pl.exceptions.PolarsError as error:
            return f'Invalid condition: {str(error).splitlines()[0]}'
        # the columns the condition reads, e.g. ['asset_class']
        condition_columns = condition_expr.meta.root_names()
        unknown_columns = [
            name for name in condition_columns if name not in data_columns
        ]
        if unknown_columns:
            return (
                f'Invalid condition: it reads {unknown_columns}, which are '
                f'not columns of the target dataset {data_columns}.'
            )
        scope_lf = target_lf.filter(condition_expr)
    else:
        scope_lf = target_lf

    # --- build the row checks. Each one is a Polars expression that
    # gives True or False for every single row, not one answer for the
    # whole column
    # per formula column: True in the rows where it holds a value to
    # compute with, i.e. not null and, in a float column, not NaN (NaN is
    # not null to Polars), e.g. False for a cash row whose quantity is NaN
    has_value = {}
    for name in formula_columns:
        has_value[name] = pl.col(name).is_not_null()
        if target_schema[name].is_float():
            has_value[name] = has_value[name] & pl.col(name).is_not_nan()

    # True in the rows the formula can be compared on: the target value
    # is there and every formula column holds a value
    is_known = pl.col(target_column).is_not_null()
    for name in formula_columns:
        is_known = is_known & has_value[name]

    # True in the rows where the target value is missing
    is_missing = pl.col(target_column).is_null()

    # True in the missing rows the formula can fill: every formula column
    # holds a value, except the columns an earlier step fills, which are
    # not checked, e.g. with price filled by step 1 only quantity is
    can_fill = is_missing
    for name in formula_columns:
        if name not in filled_columns:
            can_fill = can_fill & has_value[name]

    try:
        matches = _build_match_check(
            scope_lf.filter(is_known), target_column, formula_expr
        )
        # --- count in one pass over the rows: each check is True/False
        # per row, so its sum is the number of rows where it is True
        counts = (
            scope_lf.select(
                is_known.sum().alias('compared'),
                (is_known & matches).sum().alias('reproduced'),
                is_missing.sum().alias('missing'),
                can_fill.sum().alias('with_inputs'),
            )
            .collect()
            .row(0, named=True)
        )

        # --- pick the example rows, each with the formula's value added
        computed_lf = scope_lf.with_columns(formula_expr.alias('computed'))
        # known rows: mismatches first, then matching rows up to the cap
        known_rows = _pick_random_rows(
            computed_lf.filter(is_known & ~matches), COMPUTE_EXAMPLE_ROWS
        )
        if len(known_rows) < COMPUTE_EXAMPLE_ROWS:
            known_rows += _pick_random_rows(
                computed_lf.filter(is_known & matches),
                COMPUTE_EXAMPLE_ROWS - len(known_rows),
            )
        # missing rows: those the formula can fill, to show its values;
        # when there are none, any missing rows, to show what is missing
        missing_rows = _pick_random_rows(
            computed_lf.filter(can_fill), COMPUTE_EXAMPLE_ROWS
        ) or _pick_random_rows(
            computed_lf.filter(is_missing), COMPUTE_EXAMPLE_ROWS
        )
    except pl.exceptions.PolarsError as error:
        # e.g. a formula that multiplies text
        return f'Invalid formula or condition: {str(error).splitlines()[0]}'

    passed, result = _judge_compute_check(
        counts, target_column, formula_columns
    )
    return json.dumps(
        {
            'passed': passed,
            'result': result,
            'known_values_compared_count': counts['compared'],
            'known_values_reproduced_count': counts['reproduced'],
            'matching_missing_values_count': counts['missing'],
            'missing_values_with_inputs_count': counts['with_inputs'],
            'known_rows': known_rows,
            'missing_rows': missing_rows,
        },
        default=str,
    )


@tool
def query_target_dataset(
    sql: str,
    target_s3_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Run a SELECT against the full target dataset, registered as
    table `target`. Use this for aggregate results, filtered row sets,
    and anything else that `explore_target_rows` can't answer. Results
    are capped at 50 rows; truncation is noted.

    SQL syntax rules:
    - Column names are case-sensitive.
    - NULL comparisons need `IS NULL` / `IS NOT NULL`, not `= NULL`.
    - String literals use single quotes.

    Args:
        sql: A single SELECT statement against table `target`. Examples:
            - Aggregate: "SELECT country, COUNT(*) AS n FROM target
              GROUP BY country ORDER BY n DESC"
            - Filtered rows: "SELECT * FROM target WHERE country IS
              NULL AND ticker IS NOT NULL LIMIT 10"

    Returns:
        Formatted multi-line string showing the query result as a
        table (column headers + up to 50 rows of values). If the query
        failed for any reason, returns a plain string starting with
        `Query failed:` instead.
    """

    # TODO: dispatching via the imported task couples the graph worker to
    # sandbox dependencies. Use celery_app.send_task by name instead
    # (see notebook_executor).
    async_result = run_sql_query.apply_async(
        kwargs={'dataset_s3_uri': target_s3_uri, 'sql': sql},
    )
    try:
        return async_result.get(timeout=SQL_TOOL_TIMEOUT_S)
    except CeleryTimeoutError:
        async_result.revoke(terminate=True, signal='SIGKILL')
        return f'Query failed: exceeded {SQL_TOOL_TIMEOUT_S}s time limit'
    except WorkerLostError as error:
        return f'Query failed: execution worker crashed ({error})'
    except SoftTimeLimitExceeded as error:
        return f'Query failed: worker soft-time-limit exceeded ({error})'
    except Exception as error:
        return f'Query failed: {error}'


# ---------------------------------------------------------------------------
# Source tools
# ---------------------------------------------------------------------------


@tool
def list_sources(
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
) -> str:
    """Lists all available source datasets with their handles,
    descriptions, file types, column schemas, and candidate key columns
    (high uniqueness). Use this first to see what sources are available
    before drilling into specific ones. No arguments needed."""
    sources = []
    for source in sources_metadata:
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        handle = source.semantic_handle or source.source_handle
        info: dict = {
            'handle': handle,
            'original_filename': source.original_filename,
        }
        # text description of the source
        if source.description:
            info['description'] = source.description
        if source.schema_info:
            info['n_rows'] = source.schema_info.get('n_rows')
            info['n_cols'] = source.schema_info.get('n_cols')
            info['columns'] = source.schema_info.get('column_names', [])
            # identify candidate keys: columns with >0.9 uniqueness
            try:
                source_lf = _scan_source_file(source.uri)
                column_names = source_lf.collect_schema().names()
                # one row with one column per source column, holding its
                # uniqueness ratio, e.g. {'company': 1.0, 'country': 0.05}
                uniqueness_ratios = (
                    source_lf.select(
                        [
                            _build_uniqueness_ratio(column).alias(column)
                            for column in column_names
                        ]
                    )
                    .collect()
                    .row(0, named=True)
                )
                candidate_keys = [
                    column
                    for column, uniqueness_ratio in uniqueness_ratios.items()
                    if uniqueness_ratio > NEAR_UNIQUE_RATIO
                ]
                info['candidate_key_columns'] = candidate_keys
            except Exception:
                info['candidate_key_columns'] = []
        sources.append(info)
    return json.dumps({'sources': sources}, default=str)


@tool
def explore_source_rows(
    source_handle: str,
    n_rows: int,
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
    columns: Optional[list[str]] = None,
) -> str:
    """Returns rows picked at random from a specific source dataset,
    different ones on each call.

    Args:
        source_handle: Handle returned by list_sources.
        n_rows: Number of rows to return (capped at 20).
        columns: Column names to include. Returns all columns if not set.
    """
    source = _resolve_source(source_handle, sources_metadata)
    random_rows = _pick_random_rows(
        _scan_source_file(source.uri), min(n_rows, MAX_SAMPLE_ROWS), columns
    )
    return json.dumps(
        {'source': source_handle, 'sample_rows': random_rows},
        default=str,
    )


@tool
def explore_source_column(
    source_handle: str,
    column: str,
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
) -> str:
    """Returns value counts (top 20) and basic statistics for a
    specific column in a specific source dataset. Includes numeric
    statistics (min, max, mean) when applicable. For a column where
    nearly every value is distinct, it shows 5 example values instead
    of value counts.

    Args:
        source_handle: Handle returned by list_sources.
        column: Exact column name from the source dataset.
    """
    source = _resolve_source(source_handle, sources_metadata)
    # e.g. {"source": "companies", "column": "country", "dtype": "String",
    # "total_rows": 60, "null_count": 0, "unique_count": 3, ...,
    # "top_values": [{"value": "FR", "count": 20}, ...]}
    column_stats = {
        'source': source_handle,
        # ** copies every key and value of the column's statistics into
        # this dict, after the source handle
        **_describe_column(_scan_source_file(source.uri), column),
    }
    return json.dumps(column_stats, default=str)


# ---------------------------------------------------------------------------
# Web source tools
# ---------------------------------------------------------------------------


@tool
def find_web_sources(query: str) -> str:
    """Search the web for factual information. Use only when source
    files and target data cannot provide the needed values. Use it to
    find a source that likely holds the missing values. Do not use it
    to confirm that the source actually holds them. When you are
    confident that a result holds the missing values, write a web lookup
    step for it and run `check_web_lookup_step` to confirm that it fills
    them. When a result likely holds them but you need to see the page
    to be sure, open it with `open_url` first. When none of the results
    this search returns likely holds them, search again with another
    query.

    Args:
        query: Search query describing the factual information needed.

    Returns:
        A JSON list of up to 5 search results, each with `url` and
        `text`, the result's title and snippet.
    """
    started = time.monotonic()
    pages = search(query, max_results=WEB_SEARCH_RESULTS)
    # the url and text of each result, as a web lookup step sees them
    results = [{'url': page['url'], 'text': page['text']} for page in pages]
    result = json.dumps(results, default=str, indent=2)
    # a Tavily search is 1 credit; it goes to the planner's cost row
    cost = record_tavily_credits('planner', 1)
    # chars is what this call adds to the planner's context
    log.info(
        '🔎 [find_web_sources] query=%r results=%d chars=%d seconds=%.1f '
        'tavily_credits=1 cost=%s',
        query,
        len(results),
        len(result),
        time.monotonic() - started,
        format_cost(cost),
    )
    return result


@tool
def open_url(
    url: str,
    source_type: Literal['api', 'page'],
    start: int = 0,
) -> str:
    """Open one web page or API URL and read its text. Use it to see
    whether a page can likely be used as a source, to read an API's
    documentation, or to see an API's response before writing a
    web_lookup spec. Open only pages that likely hold the missing
    values. Each call shows 10,000 characters. The result gives the
    page's total length. Only call it again with `start` set to the
    returned `end` when the part you need is likely beyond what was
    shown.

    Args:
        url: The full URL of the page or API request.
        source_type: "page" for a web page, "api" for an API URL that
            returns data such as JSON.
        start: Optional. The character position to read from. Leave it
            unset to read from the beginning.

    Returns:
        JSON with `url`, `total_chars`, `start`, `end` and `text`. `text`
        is empty when the URL could not be opened.
    """
    started = time.monotonic()
    window = web_lookup.open_url(url, source_type, start)
    result = json.dumps(window, default=str)
    # Tavily opens a page for 1 credit per 5 pages; an API URL is a plain
    # HTTP request and costs nothing
    credits = 0.2 if source_type == 'page' else 0.0
    cost = record_tavily_credits('planner', credits)
    # chars is what this call adds to the planner's context
    log.info(
        '📄 [open_url] url=%s chars=%d total_chars=%d seconds=%.1f '
        'tavily_credits=%.1f cost=%s',
        url,
        len(result),
        window['total_chars'],
        time.monotonic() - started,
        credits,
        format_cost(cost),
    )
    return result


@tool
def web_source_spot_check(
    key_columns: list[str],
    source_type: Literal['api', 'page', 'search'],
    request_template: str,
    extract_instructions: dict[str, str],
    target_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Check whether a web_lookup spec returns the correct missing values
    for the step's target columns. Call it for every web lookup step
    before putting the step in the plan. It confirms that the source
    actually holds the values, that the request and extract
    instructions return them correctly and in the right format, and
    that they are found for the rows that are missing. A step that skips
    this check can fill wrong values or none, and that only shows after
    the whole run.

    The check runs the spec on up to 3 rows whose target values are
    known, with those values hidden, and on up to 3 rows whose values
    are missing. The spec works when it finds the actual values for the
    known rows and finds values for the missing rows. When it does not,
    revise the spec and run the check again. If no spec works, plan no
    web lookup step for these values.

    Known rows show the actual value next to the found value. Rows where
    nothing was found show the start of the page that came back. This
    shows what to correct: a page about something else points to a
    wrong source or request, and a page that states the value points to
    an extract instruction that misses it. Rows are picked at random.
    Run the check again on the same spec only when the result is mixed,
    e.g. one known row is wrong, to test more rows.

    Args:
        key_columns: The target columns whose values identify each
            missing value, e.g. ["museum_name"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL, with key column
            names in braces.
        extract_instructions: One instruction per target column, saying
            what to read from the response and in which format.

    Returns:
        JSON with `known_rows` (key_value, actual, found, urls) and
        `missing_rows` (key_value, found, urls), plus `page_excerpt` for
        rows where nothing was found. A plain string starting with
        `Validation error:` when the spec is invalid.
    """
    try:
        report = web_lookup.spot_check(
            pl.scan_parquet(target_uri),
            key_columns,
            source_type,
            request_template,
            extract_instructions,
        )
    except (ValueError, pl.exceptions.PolarsError) as exc:
        return f'Validation error: {exc}'
    return json.dumps(report, default=str)
