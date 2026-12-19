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
from celery.result import allow_join_result
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.constants import NUMERIC_TYPES, TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.cost_and_runtime import (
    add_web_search_cost_to_trace,
    format_cost,
    record_tavily_credits,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    _build_rle_mask,
    classify_missing_pattern,
)
from solantis_mvp.worker.helpers.source_profiling import scan_source_file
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
def explore_target_columns(
    columns: list[str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
) -> str:
    """Returns detailed statistics for columns of the target dataset: per
    column its null count, unique count, uniqueness ratio, top 20 most
    frequent values, and basic numeric statistics if applicable. For a
    column where nearly every value is distinct, it shows 5 example
    values instead of the most frequent ones. Use this after
    explore_target_schema to drill into specific columns. To explore more
    than one column, pass all of them in one call.

    Args:
        columns: Exact column names from the target dataset.
    """
    # one statistics dict per column, e.g. [{"column": "score", "dtype":
    # "Float64", "total_rows": 120, "null_count": 12, "unique_count": 109,
    # "uniqueness_ratio": 1.0, "top_values": [...], "min": 1.5, ...}]
    return json.dumps(
        [_describe_column(target_lf, column) for column in columns],
        default=str,
    )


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


# TODO: tell the planner agent clearer what the step check tools do (test lookup
# keys, joins and formulas, count the cells a step fills), so it uses them
# instead of SQL for that; planner agent prompt or tool description fix.
@tool
def query_with_sql(
    sql: str,
    target_s3_uri: Annotated[str, InjectedToolArg],
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
) -> str:
    """Run a SELECT against the full target dataset, registered as
    table `target`, and against each source that is a CSV or Parquet
    file, registered under its handle from `list_sources`. Use this for
    aggregate results, filtered row sets, and anything else that
    `explore_target_rows` and `explore_source_rows` can't answer.
    Results are capped at 50 rows; truncation is noted.

    SQL syntax rules:
    - Column names are case-sensitive.
    - NULL comparisons need `IS NULL` / `IS NOT NULL`, not `= NULL`.
    - String literals use single quotes.

    Args:
        sql: A single SELECT statement against table `target` and the
            source tables. Examples:
            - Aggregate: "SELECT country, COUNT(*) AS n FROM target
              GROUP BY country ORDER BY n DESC"
            - Filtered rows: "SELECT * FROM target WHERE country IS
              NULL AND ticker IS NOT NULL LIMIT 10"
            - Join: "SELECT t.ticker, s.sector FROM target t JOIN
              exchange_listing s ON t.ticker = s.ticker WHERE t.sector
              IS NULL LIMIT 10"

    Returns:
        Formatted multi-line string showing the query result as a
        table (column headers + up to 50 rows of values). If the query
        failed for any reason, returns a plain string starting with
        `Query failed:` instead.
    """
    # matches a Polars SQL function that reads a file, e.g.
    # "read_csv('/tmp/x.csv')" or "READ_PARQUET ('...')", but not a column
    # such as "read_count". Other runs' files sit on the same worker
    if re.search(r'\bread_\w+\s*\(', sql, re.IGNORECASE):
        return (
            'Query failed: SQL cannot read files, e.g. with read_csv. Query '
            'the sources by their handles from list_sources.'
        )
    # per table source its handle and the file the sandbox worker reads,
    # e.g. {"company_directory": "s3://.../directory.csv"}; a source that
    # is not a table, e.g. a JSON or PDF file, is left out
    sources = {}
    for source in sources_metadata:
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        if Path(source.uri).suffix.lower() not in ('.csv', '.parquet'):
            continue
        sources[source.semantic_handle or source.source_handle] = (
            source.s3_uri or source.uri
        )

    # TODO: dispatching via the imported task couples the graph worker to
    # sandbox dependencies. Use celery_app.send_task by name instead
    # (see notebook_executor).
    async_result = run_sql_query.apply_async(
        kwargs={
            'dataset_s3_uri': target_s3_uri,
            'sql': sql,
            'sources': sources,
        },
    )
    try:
        # the query runs on the sandbox worker, so waiting here cannot
        # deadlock the graph worker
        with allow_join_result():
            return async_result.get(timeout=SQL_TOOL_TIMEOUT_S)
    except CeleryTimeoutError:
        async_result.revoke(terminate=True, signal='SIGKILL')
        return f'Query failed: exceeded {SQL_TOOL_TIMEOUT_S}s time limit'
    except WorkerLostError as error:
        return f'Query failed: execution worker crashed ({error})'
    # the sandbox task answers its own time limit with a text, so here it is
    # the graph task's limit, which ends the run
    except SoftTimeLimitExceeded:
        async_result.revoke(terminate=True, signal='SIGKILL')
        raise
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
                source_lf = scan_source_file(source.uri)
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
            # the graph task's time limit ends the run
            except SoftTimeLimitExceeded:
                raise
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
        scan_source_file(source.uri), min(n_rows, MAX_SAMPLE_ROWS), columns
    )
    return json.dumps(
        {'source': source_handle, 'sample_rows': random_rows},
        default=str,
    )


@tool
def explore_source_columns(
    source_handle: str,
    columns: list[str],
    sources_metadata: Annotated[list[SourceMetadata], InjectedToolArg],
) -> str:
    """Returns value counts (top 20) and basic statistics for columns of
    a specific source dataset. Includes numeric statistics (min, max,
    mean) when applicable. For a column where nearly every value is
    distinct, it shows 5 example values instead of value counts. To
    explore more than one column, pass all of them in one call.

    Args:
        source_handle: Handle returned by list_sources.
        columns: Exact column names from the source dataset.
    """
    source = _resolve_source(source_handle, sources_metadata)
    source_lf = scan_source_file(source.uri)
    # one statistics dict per column, each with the source handle first,
    # e.g. [{"source": "companies", "column": "country", "dtype": "String",
    # "total_rows": 60, "null_count": 0, "unique_count": 3, ...}]
    columns_stats = []
    for column in columns:
        column_stats = {'source': source_handle}
        # puts the column's dtype, counts and values into column_stats
        column_stats.update(_describe_column(source_lf, column))
        columns_stats.append(column_stats)
    return json.dumps(columns_stats, default=str)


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
    add_web_search_cost_to_trace(1)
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
    shown. Confirm that the page states values for a few of the missing
    rows' keys, not for all of them.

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
    add_web_search_cost_to_trace(credits)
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
