"""Fetch web text for the rows whose values are missing."""

import logging
import os
import string
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Literal, Optional, TypedDict
from urllib.parse import quote

import polars as pl
import requests  # type: ignore[import-untyped]
from tavily import TavilyClient  # type: ignore[import-untyped]

log = logging.getLogger(__name__)

SourceType = Literal['api', 'page', 'search']

# requests sent at the same time; fits the Tavily dev key's 100/minute
MAX_WORKERS = 8
# search results read per query, each with its page text
SEARCH_RESULTS = 3
# safety cap per page (~50k tokens); fits long list pages, e.g. the list of
# S&P 500 companies (~156k characters)
MAX_PAGE_CHARS = 200_000
# a request slower than this counts as failed
REQUEST_TIMEOUT_SECONDS = 30
# waits before the retries of a failed request
RETRY_WAITS_SECONDS = (2, 4)
# characters of a page shown per open_url call
PAGE_WINDOW_CHARS = 10_000
# most distinct web requests one step sends. A search costs about $0.01
# (Tavily plus Haiku reading the snippets), so 100 is about $1.00
# TODO: replace with the allowance a paying user buys once billing exists.
DEFAULT_MAX_WEB_REQUESTS = 100
# the column of fetch's output with each key value's missing target cells,
# which extract reads to count the cells it skips
MISSING_CELLS_COLUMN = '__missing_cells'


class Page(TypedDict):
    """One web page or API response: its URL and its text.

    A request returns a list of pages: three for a search, one for a
    page or API, none when the request failed. `has_page_text` is False
    for a search result, whose text is only its title and snippet, and
    True for a page or API response, whose text is the whole page.
    """

    url: str
    text: str
    has_page_text: bool


class PageWindow(TypedDict):
    """A part of one page's text, for reading a long page in parts.

    `total_chars` is the page's full length; `start` and `end` are the
    character positions of the shown `text`.
    """

    url: str
    total_chars: int
    start: int
    end: int
    text: str


def _check_request_template(
    request_template: str, key_columns: list[str]
) -> None:
    """Check that a request template only fills in key columns.

    Args:
        request_template: A search query or URL with key column names in
            braces, e.g. "{arrival_airport_code} airport city", or a
            fixed URL without braces, e.g.
            "https://airports.example.com/list".
        key_columns: The step's key columns.

    Returns:
        None.

    Raises:
        ValueError: If a name in braces is not a column name ("{}",
            "{0}", "{a.b}", "{a[0]}") or not one of `key_columns`.
    """
    # the parser str.format uses: "{country} capital {year}" gives the
    # placeholders "country" and "year"; literal text after the last
    # placeholder comes back with placeholder None
    for _, placeholder, _, _ in string.Formatter().parse(request_template):
        if placeholder is None:
            continue
        # "{}" and "{0}" are positional, "{a.b}" and "{a[0]}" are
        # attribute and index access: none of them name a column
        is_positional = placeholder == '' or placeholder.isdigit()
        if is_positional or '.' in placeholder or '[' in placeholder:
            raise ValueError(
                f'placeholder {{{placeholder}}} in request template '
                f'{request_template!r} is not a column name'
            )
        if placeholder not in key_columns:
            raise ValueError(
                f'placeholder {{{placeholder}}} in request template '
                f'{request_template!r} is not a key column; key columns: '
                f'{key_columns}'
            )


def _create_tavily_client() -> TavilyClient:
    """Create a Tavily client from the TAVILY_API_KEY environment variable.

    Returns:
        A client for Tavily search and page extraction.

    Raises:
        KeyError: If TAVILY_API_KEY is not set.
    """
    return TavilyClient(api_key=os.environ['TAVILY_API_KEY'])


def search(query: str, max_results: int = SEARCH_RESULTS) -> list[Page]:
    """Run one web search and return its top results as pages.

    Args:
        query: The filled search query, e.g. "Danube river length".
        max_results: The most results to return.

    Returns:
        One page per result, its text holding the result's title and
        snippet. Example:
            [{'url': 'https://en.wikipedia.org/wiki/Danube',
              'text': 'Title: Danube - Wikipedia\\n'
                      'Snippet: The Danube is 2,850 km long, the second-'
                      'longest river in Europe ...',
              'has_page_text': False},
             ...]
    """
    response = _create_tavily_client().search(
        query=query,
        max_results=max_results,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    pages: list[Page] = []
    for result in response.get('results', []):
        if not result.get('url'):
            continue
        pages.append(
            {
                'url': result['url'],
                'text': (
                    f'Title: {result.get("title")}\n'
                    f'Snippet: {result.get("content")}'
                ),
                'has_page_text': False,
            }
        )
    return pages


def open_page(url: str) -> list[Page]:
    """Open one web page and return it as a page.

    Args:
        url: The filled page URL, e.g. "https://airports.example.com/LIS".

    Returns:
        One page holding the page text with its markup removed. Example:
            [{'url': 'https://airports.example.com/LIS',
              'text': 'Humberto Delgado Airport (LIS) ... City served: '
                      'Lisbon ...',
              'has_page_text': True}]

    Raises:
        ValueError: If Tavily could not open the page.
    """
    response = _create_tavily_client().extract(
        urls=[url], timeout=REQUEST_TIMEOUT_SECONDS
    )
    results = response.get('results', [])
    if not results:
        raise ValueError(f'could not open page {url}')
    page_text = (results[0].get('raw_content') or '')[:MAX_PAGE_CHARS]
    return [{'url': url, 'text': page_text, 'has_page_text': True}]


def _call_api(url: str) -> list[Page]:
    """Call one API URL and return its response body as a page.

    Args:
        url: The filled API URL, e.g. "https://api.zippopotam.us/us/90210".

    Returns:
        One page holding the response body, e.g. JSON. Example:
            [{'url': 'https://api.zippopotam.us/us/90210',
              'text': '{"country": "United States", "post code": '
                      '"90210", "places": [{"place name": "Beverly '
                      'Hills", "state": "California", ...}]}',
              'has_page_text': True}]

    Raises:
        requests.HTTPError: If the API answers with an error status.
    """
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return [
        {
            'url': url,
            'text': response.text[:MAX_PAGE_CHARS],
            'has_page_text': True,
        }
    ]


def _fetch_with_retries(
    fetch_one: Callable[[str], list[Page]], request: str
) -> list[Page]:
    """Run one request, retrying it when it fails.

    Waits RETRY_WAITS_SECONDS before each retry. A request that still
    fails after the last retry returns no pages, so its rows stay
    unfilled and the step goes on.

    Args:
        fetch_one: The request function for the source type, e.g.
            `_call_api`.
        request: The filled query or URL, e.g. "LIS airport city".

    Returns:
        The pages from the first attempt that succeeded, each with its
        `url` and `text`, or an empty list when every attempt failed.
    """
    waits_before_attempt = (0, *RETRY_WAITS_SECONDS)
    for attempt, wait_seconds in enumerate(waits_before_attempt, start=1):
        time.sleep(wait_seconds)
        try:
            return fetch_one(request)
        except Exception as exc:
            log.warning(
                'web request failed attempt=%d/%d request=%r error=%s',
                attempt,
                len(waits_before_attempt),
                request,
                exc,
            )
    return []


def _choose_request_function(
    source_type: SourceType,
) -> Callable[[str], list[Page]]:
    """Choose the function that sends one request of a source type.

    Args:
        source_type: "api", "page" or "search".

    Returns:
        The function that takes a filled query or URL and returns its
        pages, e.g. `_call_api` for "api".
    """
    request_functions: dict[str, Callable[[str], list[Page]]] = {
        'api': _call_api,
        'page': open_page,
        'search': search,
    }
    return request_functions[source_type]


def _fetch(
    rows: pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    source_type: SourceType,
    request_template: str,
    max_web_requests: int,
) -> pl.LazyFrame:
    """Fetch the web pages for the key value of each row.

    Fills the request template with each key value and sends each
    distinct request once, in parallel. Key values that fill in the
    template the same way share one request and its pages. Rows with an
    empty key column have nothing to look up and are left out. Only the
    first `max_web_requests` distinct requests are sent; key values past
    them get no pages, and the missing target cells of their rows are
    printed as over the web request limit.

    Args:
        rows: The target rows to fetch pages for.
        target_columns: The columns this step fills, whose empty cells
            each key value's rows count, e.g. ["arrival_city"].
        key_columns: The columns holding each row's key value, e.g.
            ["arrival_airport_code"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL with key column names
            in braces, e.g. "{arrival_airport_code} airport city".
        max_web_requests: The most distinct requests to send.

    Returns:
        One row per key value with the key columns, the empty target
        cells of its rows, `request` (the filled query or URL) and `pages`
        (the url, text and has_page_text of each page the request
        returned). Example:
            arrival_airport_code | __missing_cells | request          | pages
            LIS                  | 2               | LIS airport city | [...]
            JFK                  | 1               | JFK airport city | [...]

    Raises:
        ValueError: If a key column is not in `rows`, or the request
            template fills in a column that is not a key column.
    """
    # stop when a key column is not in the rows
    row_columns = rows.collect_schema().names()
    missing_key_columns = [col for col in key_columns if col not in row_columns]
    if missing_key_columns:
        raise ValueError(
            f'key columns {missing_key_columns} are not in the rows; '
            f'columns: {row_columns}'
        )
    # stop when the template fills in a column that is not a key column
    _check_request_template(request_template, key_columns)

    # count rows with an empty key column, which cannot be looked up
    rows_without_key = (
        rows.filter(pl.any_horizontal(pl.col(key_columns).is_null()))
        .select(pl.len())
        .collect()
        .item()
    )
    if rows_without_key:
        log.warning(
            '%d rows have an empty key column and are not looked up',
            rows_without_key,
        )

    # one row per distinct key value, in the order of its first row, with
    # the empty target cells of its rows
    key_values = (
        rows.drop_nulls(key_columns)
        .group_by(key_columns, maintain_order=True)
        .agg(
            pl.sum_horizontal(pl.col(target_columns).is_null())
            .sum()
            .alias(MISSING_CELLS_COLUMN)
        )
        .collect()
    )

    # fill the template with each key value's values, e.g. "LIS airport
    # city"; in a page or API URL each value is encoded, e.g. "Arthur J.
    # Gallagher & Co." as "Arthur%20J.%20Gallagher%20%26%20Co."
    is_url = source_type in ('page', 'api')
    requests_per_key_value = [
        request_template.format(
            **{
                column: quote(str(value), safe='') if is_url else value
                for column, value in key_value.items()
            }
        )
        for key_value in key_values.select(key_columns).iter_rows(named=True)
    ]
    # dict.fromkeys drops repeated requests and keeps their order
    distinct_requests = list(dict.fromkeys(requests_per_key_value))
    # keep only the first max_web_requests requests; the key values of
    # the skipped ones get no pages, as when a request fails
    if len(distinct_requests) > max_web_requests:
        log.warning(
            'web lookup skips %d of %d requests over the cap of %d',
            len(distinct_requests) - max_web_requests,
            len(distinct_requests),
            max_web_requests,
        )
        # the empty cells of the key values whose request is skipped,
        # printed for the run's record of what the limit left empty, e.g.
        # "📏 [web lookup] limit=web_requests cells_over_limit=340"
        skipped_requests = distinct_requests[max_web_requests:]
        cells_over_limit = key_values.filter(
            pl.Series(requests_per_key_value).is_in(skipped_requests)
        )[MISSING_CELLS_COLUMN].sum()
        print(
            '📏 [web lookup] limit=web_requests '
            f'cells_over_limit={cells_over_limit}'
        )
        distinct_requests = distinct_requests[:max_web_requests]

    # send each distinct request once, MAX_WORKERS at a time; map calls
    # _fetch_with_retries(fetch_one, request) for each request
    fetch_one = _choose_request_function(source_type)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        fetched_pages = list(
            pool.map(
                _fetch_with_retries,
                [fetch_one] * len(distinct_requests),
                distinct_requests,
            )
        )
    log.info(
        'web lookup sent %d requests for %d key values',
        len(distinct_requests),
        key_values.height,
    )
    # printed, since logging in the notebook kernel is dropped; the sandbox
    # task reads this line into the run's cost table, e.g.
    # "💰 [fetch] source_type=search requests=13"
    print(
        f'💰 [fetch] source_type={source_type} '
        f'requests={len(distinct_requests)}'
    )

    # look up each key value's pages through its request, e.g.
    # {"LIS airport city": [{url, text, has_page_text}, ...]}; a skipped
    # request has none
    pages_per_request = dict(zip(distinct_requests, fetched_pages))
    pages_per_key_value = [
        pages_per_request.get(request, []) for request in requests_per_key_value
    ]

    # add each key value's request and pages as columns
    pages_dtype = pl.List(
        pl.Struct(
            {'url': pl.Utf8, 'text': pl.Utf8, 'has_page_text': pl.Boolean}
        )
    )
    return key_values.with_columns(
        pl.Series('request', requests_per_key_value, dtype=pl.Utf8),
        pl.Series('pages', pages_per_key_value, dtype=pages_dtype),
    ).lazy()


def fetch(
    target: pl.DataFrame | pl.LazyFrame,
    target_columns: list[str],
    key_columns: list[str],
    source_type: SourceType,
    request_template: str,
    rows_covered: Optional[dict[str, list[Any]]] = None,
    max_web_requests: int = DEFAULT_MAX_WEB_REQUESTS,
) -> pl.LazyFrame:
    """Fetch the web pages that hold the missing target column values.

    Looks up only the rows with missing values in this step's target
    columns, and of those only the rows matching `rows_covered` when it
    is given. Each row is looked up by its key value, the values in its
    key columns, which fill in the request template. Rows with the same
    key value share one request. `extract` then reads the missing values
    out of the returned pages. Only the first `max_web_requests` distinct
    requests are sent; key values past them get no pages and stay
    unfilled.

    Args:
        target: The target dataset, e.g. `df` in the step notebook.
        target_columns: The columns this step fills, e.g.
            ["arrival_city"].
        key_columns: The columns holding each row's key value, e.g.
            ["arrival_airport_code"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL with key column names
            in braces, e.g. "{arrival_airport_code} airport city".
        rows_covered: The column values a row must have to be looked up,
            for a source that holds the values of only some rows, e.g.
            {"country": ["Portugal", "Spain"]}. A row matches when its
            value is one of a column's values, in every column named.
            None looks up every row with missing values.
        max_web_requests: The most distinct requests to send.

    Returns:
        One row per key value with the key columns, the empty target
        cells of its rows, the filled `request` and the `pages` it
        returned, each page with its url, text and has_page_text. Example:
            arrival_airport_code | __missing_cells | request          | pages
            LIS                  | 2               | LIS airport city | [...]

    Raises:
        ValueError: If a target, key or rows_covered column is not in
            `target`, or the request template fills in a column that is
            not a key column.
    """
    target_lf = target.lazy()
    rows_covered = rows_covered or {}

    # stop when a target or rows_covered column is not in the target
    target_schema_columns = target_lf.collect_schema().names()
    unknown_columns = [
        col
        for col in [*target_columns, *rows_covered]
        if col not in target_schema_columns
    ]
    if unknown_columns:
        raise ValueError(
            f'columns {unknown_columns} are not in the target; columns: '
            f'{target_schema_columns}'
        )

    # rows with missing values in any of this step's target columns
    rows_to_fill = target_lf.filter(
        pl.any_horizontal(pl.col(target_columns).is_null())
    )
    # the source holds only the rows matching every filter column, so the
    # others are never requested and stay missing for other steps
    for column, values in rows_covered.items():
        rows_to_fill = rows_to_fill.filter(pl.col(column).is_in(values))
    return _fetch(
        rows_to_fill,
        target_columns,
        key_columns,
        source_type,
        request_template,
        max_web_requests,
    )


def open_url(
    url: str,
    source_type: Literal['api', 'page'],
    start: int = 0,
) -> PageWindow:
    """Open one page or API URL and return its text.

    Shows PAGE_WINDOW_CHARS characters from `start`. For a longer page,
    call again with `start` set to the previous `end` to read on.

    Args:
        url: A page or API URL, e.g. "https://docs.example.org/rates".
        source_type: "page" for a web page, "api" for an API URL.
        start: The character position the shown text starts at; 0 shows
            the beginning.

    Returns:
        The URL, the page's full length, and the shown part with its
        start and end position. The text is empty when the URL could not
        be opened. Example:
            {"url": "https://docs.example.org/rates", "total_chars":
             82000, "start": 0, "end": 10000, "text": "Exchange rates
             API ..."}
    """
    # a page or API URL returns one page; none when every attempt failed
    pages = _fetch_with_retries(_choose_request_function(source_type), url)
    page_text = pages[0]['text'] if pages else ''
    end = min(start + PAGE_WINDOW_CHARS, len(page_text))
    return {
        'url': url,
        'total_chars': len(page_text),
        'start': start,
        'end': end,
        'text': page_text[start:end],
    }
