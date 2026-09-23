"""Read-only exploration tools for the planner agent.

Target tools operate on the sampled parquet at target_dataset_uri.
Source tools operate on local files referenced by sources_metadata.
"""

import json
import logging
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

from solantis_mvp.worker.helpers.llm_cost import (
    format_cost,
    record_tavily_credits,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.tasks.run_sql_query import run_sql_query
from solantis_operators import web_lookup
from solantis_operators.web_lookup.fetch import search

log = logging.getLogger('solantis.graph')

MAX_SAMPLE_ROWS = 50
MAX_VALUE_COUNTS = 20
# search results shown to the planner per find_web_sources call
WEB_SEARCH_RESULTS = 5
SQL_TOOL_TIMEOUT_S = 30  # tool-side wait; Celery task hard-kills at 35s


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _read_source_file(uri: str) -> pl.DataFrame:
    """Read a local source file as a Polars DataFrame.

    Supports CSV and Parquet based on file extension.
    """
    ext = Path(uri).suffix.lower()
    if ext == '.parquet':
        return pl.read_parquet(uri)
    if ext == '.csv':
        return pl.read_csv(uri, infer_schema_length=10_000)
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


def _uniqueness_ratio(series: pl.Series) -> float:
    """Fraction of non-null values that are unique."""
    non_null = series.drop_nulls()
    if len(non_null) == 0:
        return 0.0
    return round(non_null.n_unique() / len(non_null), 4)


def _compact_value_counts(series: pl.Series, top_n: int) -> list[dict]:
    """Return top_n most frequent values with counts."""
    counts = series.drop_nulls().value_counts(sort=True).head(top_n)
    col_name = series.name
    return [
        {'value': str(row[col_name]), 'count': row['count']}
        for row in counts.to_dicts()
    ]


# ---------------------------------------------------------------------------
# Target tools (sample mode)
# ---------------------------------------------------------------------------


@tool
def explore_target_schema(
    target_df: Annotated[pl.DataFrame, InjectedToolArg],
) -> str:
    """Returns column names, data types, null counts, and uniqueness
    ratios (unique non-null values / total non-null values) for the
    target dataset. Use this first to understand the structure of the
    target before exploring specific columns. No arguments needed."""
    schema = []
    for col_name in target_df.columns:
        if col_name == 'solantis_idx':
            continue
        series = target_df[col_name]
        schema.append(
            {
                'column': col_name,
                'dtype': str(series.dtype),
                'null_count': int(series.null_count()),
                'uniqueness_ratio': _uniqueness_ratio(series),
            }
        )
    return json.dumps(
        {
            'n_rows': target_df.height,
            'n_cols': len(schema),
            'columns': schema,
        }
    )


@tool
def explore_target_rows(
    n_rows: int,
    target_df: Annotated[pl.DataFrame, InjectedToolArg],
    columns: Optional[list[str]] = None,
) -> str:
    """Returns sample rows from the target dataset. Use this to see
    actual values and patterns in the data.

    Args:
        n_rows: Number of rows to return (capped at 50).
        columns: Column names to include. Returns all columns if not set.
    """
    n_rows = min(n_rows, MAX_SAMPLE_ROWS)
    df = target_df
    if columns:
        df = df.select(columns)
    sample = df.sample(min(n_rows, df.height), seed=42)
    return json.dumps(
        {'sample_rows': sample.to_dicts()},
        default=str,
    )


@tool
def explore_target_column(
    column: str,
    target_df: Annotated[pl.DataFrame, InjectedToolArg],
) -> str:
    """Returns detailed statistics for a single column in the target
    dataset: null count, unique count, uniqueness ratio, top 20 most
    frequent values, and basic numeric statistics if applicable. Use
    this after explore_target_schema to drill into specific columns.

    Args:
        column: Exact column name from the target dataset.
    """
    series = target_df[column]
    non_null = series.drop_nulls()

    stats = {
        'column': column,
        'dtype': str(series.dtype),
        'total_rows': target_df.height,
        'null_count': int(series.null_count()),
        'unique_count': int(series.n_unique()),
        'uniqueness_ratio': _uniqueness_ratio(series),
        'top_values': _compact_value_counts(series, MAX_VALUE_COUNTS),
    }

    if non_null.dtype in (pl.Float64, pl.Float32, pl.Int64, pl.Int32):
        stats['min'] = float(non_null.min())  # type: ignore[arg-type]
        stats['max'] = float(non_null.max())  # type: ignore[arg-type]
        stats['mean'] = round(float(non_null.mean()), 4)  # type: ignore[arg-type]

    return json.dumps(stats, default=str)


# ---------------------------------------------------------------------------
# Target tools (full dataset)
# ---------------------------------------------------------------------------


@tool
def inspect_target_rows(
    n_rows: int,
    target_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Returns a random sample of rows from the full target dataset.
    Different rows are returned on each call. Use this to spot-check
    whether general patterns from the sample plan still look plausible
    on the full dataset. For precise counts, rates, or specific
    filtered views, use `query_target_dataset`.

    Args:
        n_rows: Number of rows to return (capped at 50).

    Returns:
        JSON object with `random_full_target_rows` — a list of row dicts.
    """
    n_rows = min(n_rows, MAX_SAMPLE_ROWS)
    df = pl.read_parquet(target_uri)
    sample = df.sample(min(n_rows, df.height))
    return json.dumps(
        {'random_full_target_rows': sample.to_dicts()},
        default=str,
    )


@tool
def query_target_dataset(
    sql: str,
    target_s3_uri: Annotated[str, InjectedToolArg],
) -> str:
    """Run a SELECT against the full target dataset, registered as
    table `target`. Use this for aggregate results, filtered row sets,
    and anything else that `inspect_target_rows` can't answer. Results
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
        if source.source_handle == 'target_internal':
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
                uri = source.uri
                df = _read_source_file(uri)
                candidate_keys = [
                    col
                    for col in df.columns
                    if _uniqueness_ratio(df[col]) > 0.9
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
) -> str:
    """Returns sample rows from a specific source dataset.

    Args:
        source_handle: Handle returned by list_sources.
        n_rows: Number of rows to return (capped at 50).
    """
    n_rows = min(n_rows, MAX_SAMPLE_ROWS)
    source = _resolve_source(source_handle, sources_metadata)
    df = _read_source_file(source.uri)
    sample = df.sample(min(n_rows, df.height), seed=42)
    return json.dumps(
        {'source': source_handle, 'sample_rows': sample.to_dicts()},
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
    statistics (min, max, mean) when applicable.

    Args:
        source_handle: Handle returned by list_sources.
        column: Exact column name from the source dataset.
    """
    source = _resolve_source(source_handle, sources_metadata)
    df = _read_source_file(source.uri)
    series = df[column]
    non_null = series.drop_nulls()
    stats = {
        'source': source_handle,
        'column': column,
        'dtype': str(series.dtype),
        'total_rows': df.height,
        'null_count': int(series.null_count()),
        'unique_count': int(series.n_unique()),
        'uniqueness_ratio': _uniqueness_ratio(series),
        'top_values': _compact_value_counts(series, MAX_VALUE_COUNTS),
    }

    if non_null.dtype in (pl.Float64, pl.Float32, pl.Int64, pl.Int32):
        stats['min'] = float(non_null.min())  # type: ignore[arg-type]
        stats['max'] = float(non_null.max())  # type: ignore[arg-type]
        stats['mean'] = round(float(non_null.mean()), 4)  # type: ignore[arg-type]

    return json.dumps(stats, default=str)


# ---------------------------------------------------------------------------
# Web source tools
# ---------------------------------------------------------------------------


@tool
def find_web_sources(query: str) -> str:
    """Search the web for factual information. Use only when source
    files and target data cannot provide the needed values. Use it to
    find a source that likely holds the missing values. Do not use it
    to confirm that the source actually holds them. Use
    web_source_spot_check instead.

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
    values. It can be called at most 2 times per plan, and each call
    shows 10,000 characters. The result gives the page's total length.
    Only call it again with `start` set to the returned `end` when the part you
    need is likely beyond what was shown.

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
