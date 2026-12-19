"""Read missing values out of fetched web pages."""

import json
import logging
import os
import re
from typing import Any, Optional, cast

import polars as pl
from langchain_anthropic import ChatAnthropic
from langchain_core.tracers.langchain import wait_for_all_tracers
from langsmith.run_helpers import tracing_context
from langsmith.utils import ContextThreadPoolExecutor
from pydantic import BaseModel, Field

from solantis_operators.web_lookup.fetch import (
    MISSING_CELLS_COLUMN,
    SEARCH_RESULTS,
    Page,
    open_page,
)

log = logging.getLogger(__name__)

# small, fast model for reading values out of page text
EXTRACT_MODEL = 'claude-haiku-4-5-20251001'
# calls sent at the same time; the Anthropic rate limit is shared with the
# agents
MAX_WORKERS = 8
# most key values one extract call answers from one shared response, e.g. a
# page that lists all airports
KEY_VALUES_EXTRACTED_PER_CALL = 50
# most calls one step makes on full page text. A call costs at most about
# $0.06 (a 200k-character page plus 50 answers), so 12 is about $0.72
MAX_PAGE_READS = 12
# characters of a search result's page read when the snippets lacked the
# value; facts about one entity sit near the top of its page
FALLBACK_PAGE_CHARS = 30_000
# a page longer than this is read only around its key values: long pages
# are lists (a row per key value) or padded by navigation, e.g. the S&P 500
# list page (200,000); articles and product pages are shorter
LARGE_PAGE_CHARS = 50_000
# characters kept before and after each occurrence of a key value on a
# large page; on a list page the value sits in the key value's row
WINDOW_CHARS = 500
# written between two windows of one page, e.g. "...ACME\n…\nBRK.B..."
WINDOW_SEPARATOR = '\n…\n'

SYSTEM_PROMPT = """\
You find values on web pages.

You get a numbered list of key values and the pages to search. A key \
value identifies one value to find. It is a single named value or a \
combination of named values. For example, "isbn = 978-0-14-143951-8" \
identifies one book and points to that book's publisher. "country = \
Japan, year = 2020" points to Japan's population in 2020, which is a \
different value from Japan's population in 2010.

Each key value points to exactly one value for each name listed under \
values to find. Find that value on the pages and write it in the format \
its instruction asks for.

A page states a value when its text names that value for this key value. \
For example, for "country = Japan, year = 2020", the text "Japan had a \
population of 126.1 million in 2020" states the population, and "Japan's \
population was 128.1 million in 2010" states nothing for 2020. Take values \
only from what the pages state. A page about a different key value states \
nothing for this key value, and neither does a related fact, such as the \
country when the city is asked for.

Match each key value only to text that names EXACTLY that key value. A \
similar name is a different key value. "Hotel Avenida Palace" is not \
"Hotel Avenida", flight "TP1353" is not "TP1352", and product "iPhone 15 \
Pro" is not "iPhone 15". When no text on the pages names this exact key \
value, return null for it, even when the pages name similar ones. The \
same item written another way is the same key value, such as "Apple Inc." \
and "Apple", or ISBN "978-0-14-143951-8" and "9780141439518".

Several pages can state the same value in different words, such as \
"Lisbon" and "Lisbon, Portugal", or "1,200" and "1200". That is one \
value. When pages state different values for the same key value, such as \
"Lisbon" and "Porto", return null for it.

Return null when no page states the value. For every value you return, \
give the URL of the page that states it. Answer every key value by its \
number."""


class ValueAnswer(BaseModel):
    """One value found for a key value and the page that states it."""

    name: str = Field(
        description=(
            'The name of the value as listed under values to find, e.g. '
            '"population".'
        )
    )
    value: Optional[str] = Field(
        description=(
            'The value a page states, written as the instruction asks, or '
            'null when no page states it or pages state different values.'
        )
    )
    url: Optional[str] = Field(
        description='The URL of the page that states the value, or null.'
    )


class KeyValueAnswer(BaseModel):
    """The values found for one numbered key value."""

    number: int = Field(
        description='The number of the key value this answers, e.g. 1.'
    )
    values: list[ValueAnswer] = Field(
        description='One answer per name listed under values to find.'
    )


class Answers(BaseModel):
    """The extract LLM's reply: one answer per numbered key value.

    Example:
        {"answers": [{"number": 1, "values": [{"name": "population",
        "value": "126.1 million", "url": "https://..."}]}]}
    """

    answers: list[KeyValueAnswer] = Field(
        description='One answer per numbered key value.'
    )


def _create_extract_task(
    key_columns: list[str],
    key_values: list[dict[str, Any]],
    pages: list[Page],
    extract_instructions: dict[str, str],
) -> str:
    """Create the user message that tells the extract LLM what to find.

    Args:
        key_columns: The names of the key value parts, e.g. ["compound"].
        key_values: The key values to find values for, in order, each
            mapping a key column to its value, e.g.
            [{"compound": "caffeine"}].
        pages: The page texts to read, each with its URL.
        extract_instructions: What to find per target column, e.g.
            {"molecular_formula": "Molecular formula, e.g. C8H10N4O2"}.

    Returns:
        The message with the pages first, then the values to find and
        the numbered key values. Example:
            <pages>
            <page number="1" url="https://en.wikipedia.org/wiki/Caffeine">
            Caffeine ... Formula: C8H10N4O2 ...
            </page>
            </pages>

            <values_to_find>
            - molecular_formula: Molecular formula, e.g. C8H10N4O2
            </values_to_find>

            <key_values>
            1. compound = caffeine
            </key_values>

            For each key value, find the values to find using only the
            pages above.
    """
    # each page in its own tag, with its number and URL
    page_blocks = [
        f'<page number="{page_number}" url="{page["url"]}">\n'
        f'{page["text"]}\n</page>'
        for page_number, page in enumerate(pages, start=1)
    ]
    # one line per target column with its instruction
    instruction_lines = [
        f'- {column}: {instruction}'
        for column, instruction in extract_instructions.items()
    ]
    # one numbered line per key value, e.g. "1. compound = caffeine"
    key_value_lines = [
        f'{number}. '
        + ', '.join(f'{column} = {key_value[column]}' for column in key_columns)
        for number, key_value in enumerate(key_values, start=1)
    ]
    sections = [
        '<pages>\n' + '\n'.join(page_blocks) + '\n</pages>',
        '<values_to_find>\n'
        + '\n'.join(instruction_lines)
        + '\n</values_to_find>',
        '<key_values>\n' + '\n'.join(key_value_lines) + '\n</key_values>',
        'For each key value, find the values to find using only the pages '
        'above.',
    ]
    return '\n\n'.join(sections)


def _find_windows(
    text: str,
    key_columns: list[str],
    key_value: dict[str, Any],
) -> list[tuple[int, int]]:
    """Find where one key value occurs in a page's text.

    Every part of the key value is searched for as a whole word, in its
    exact case.

    Args:
        text: The page text.
        key_columns: The key column names, e.g. ["ticker"].
        key_value: The key value, e.g. {"ticker": "MSFT"}.

    Returns:
        One (start, end) character range per occurrence of each part,
        from WINDOW_CHARS before it to WINDOW_CHARS after it, clipped to
        the text; empty when a part does not occur. Example, for "MSFT"
        at characters 30120 to 30124: [(28120, 32124)]
    """
    windows = []
    # a key value has one part per key column, e.g. {"film_title": "Dune",
    # "release_year": 1984}; each part is searched for on its own
    for column in key_columns:
        # a pattern that matches the part as a whole word in its exact case;
        # the part may hold any characters, e.g. "ON" matches in "ON Semi
        # (ON)" but not in "based on", "F" not in "Fund", "BRK.B" as is
        pattern = re.compile(
            rf'(?<!\w){re.escape(str(key_value[column]))}(?!\w)'
        )
        # every place the part occurs in the text
        matches = list(pattern.finditer(text))
        # a part that is not in the text: the key value is not on the page
        if not matches:
            return []
        # one window per place, WINDOW_CHARS before and after it, clipped
        # to the text, e.g. "MSFT" at 30120 to 30124 -> (28120, 32124)
        windows += [
            (
                max(0, match.start() - WINDOW_CHARS),
                min(len(text), match.end() + WINDOW_CHARS),
            )
            for match in matches
        ]
    return windows


def _build_page_from_windows(
    page: Page,
    windows: list[tuple[int, int]],
) -> Page:
    """Build a page whose text holds only the windows of the page's text.

    Args:
        page: A page with full text.
        windows: The (start, end) character ranges to keep, from
            _find_windows, in any order and possibly overlapping.

    Returns:
        The page with its text built from the windows in page order:
        windows that overlap joined into one, separate windows joined by
        WINDOW_SEPARATOR. Example, for the text "Apple AAPL ... Microsoft
        MSFT" and the windows around AAPL and MSFT:
            {"url": "https://...", "text": "Apple AAPL\\n…\\nMicrosoft MSFT",
             "has_page_text": True}
    """
    # join windows that overlap, going through them in page order, e.g.
    # [(0, 50), (40, 90), (200, 250)] becomes [(0, 90), (200, 250)]
    joined: list[tuple[int, int]] = []
    for start, end in sorted(windows):
        # joined[-1] is the last joined window so far; this window starts
        # before it ends, so they overlap: the last one now ends where the
        # later of the two ends, e.g. (0, 50) and (40, 90) -> (0, 90)
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        # no overlap, or the first window: it starts a new piece
        else:
            joined.append((start, end))
    # the text of each joined window, one after the other, with the
    # separator between two windows
    text = WINDOW_SEPARATOR.join(
        page['text'][start:end] for start, end in joined
    )
    return {**page, 'text': text}


def _extract_values_from_pages(
    llm: ChatAnthropic,
    key_columns: list[str],
    key_values: list[dict[str, Any]],
    pages: list[Page],
    extract_instructions: dict[str, str],
    use_windows: bool = True,
) -> list[dict[str, Any]]:
    """Call the extract LLM and map each key value to its found values.

    The task numbers the key values by their position in `key_values`
    (1, 2, ...), and the LLM answers each key value by that number. A
    page with full text longer than LARGE_PAGE_CHARS is read only around
    its key values; key values not on it stay null.

    Args:
        llm: The extract LLM.
        key_columns: The key column names, e.g. ["ticker"].
        key_values: The key values to find values for, at most
            KEY_VALUES_EXTRACTED_PER_CALL, e.g. [{"ticker": "SAP"}].
        pages: The page texts to read, each with its URL.
        extract_instructions: What to find per target column, e.g.
            {"exchange": "Stock exchange the share is listed on"}.
        use_windows: Whether to read a large page only around its key
            values; the call this makes for them passes False.

    Returns:
        One row per key value, in order: its key columns and, per target
        column, the found value and the URL of the page that states it,
        null when not found. Example:
            [{"ticker": "SAP", "exchange": "Xetra",
              "exchange_url": "https://..."}]
    """
    # names of the values to find: the target columns, e.g. ["exchange"]
    value_names = list(extract_instructions)
    # one row per key value, all values null; answers fill them in, so a
    # failed call, an unparsed reply or a skipped key value keeps nulls
    rows = [
        {
            **key_value,
            **{name: None for name in value_names},
            **{f'{name}_url': None for name in value_names},
        }
        for key_value in key_values
    ]

    # to save cost, a large page is read only around its key values: the
    # sections that mention a key value, WINDOW_CHARS each way, merged back
    # into one page
    is_large_page = (
        len(pages) == 1
        and pages[0]['has_page_text']
        and len(pages[0]['text']) > LARGE_PAGE_CHARS
    )
    if use_windows and is_large_page:
        page = pages[0]
        # per key value, its windows on the page; empty when not on it
        windows_per_key_value = [
            _find_windows(page['text'], key_columns, key_value)
            for key_value in key_values
        ]
        # the key values on the page; the others get no call and stay null
        on_page = [
            key_value
            for key_value, windows in zip(key_values, windows_per_key_value)
            if windows
        ]
        if not on_page:
            return rows
        # the page built from the windows of every key value on it
        page_from_windows = _build_page_from_windows(
            page,
            [window for windows in windows_per_key_value for window in windows],
        )
        # ask the key values on the page with its windows; use_windows=False
        # skips this block in that call
        found_rows = _extract_values_from_pages(
            llm,
            key_columns,
            on_page,
            [page_from_windows],
            extract_instructions,
            use_windows=False,
        )
        # every key value's row in the order of key_values, which the search
        # fallback relies on: its found row, or its null row when not on the
        # page, e.g. {("MSFT",): {"ticker": "MSFT", "sector": ...}}
        found_by_key = {
            tuple(row[column] for column in key_columns): row
            for row in found_rows
        }
        return [
            found_by_key.get(tuple(row[column] for column in key_columns), row)
            for row in rows
        ]

    # write the task: the pages, the values to find, the key values
    task = _create_extract_task(
        key_columns, key_values, pages, extract_instructions
    )
    # call the LLM with the Answers shape; include_raw=True also returns
    # the raw reply, which carries the token usage
    try:
        # with include_raw=True the reply is always a dict with the keys
        # raw, parsed and parsing_error
        reply = cast(
            dict[str, Any],
            llm.with_structured_output(Answers, include_raw=True)
            .with_config(run_name='extract values from page')
            .invoke([('system', SYSTEM_PROMPT), ('human', task)]),
        )
    except Exception as exc:
        log.warning(
            'extract call failed for %d key values: %s', len(key_values), exc
        )
        return rows

    usage = getattr(reply['raw'], 'usage_metadata', None) or {}
    log.info(
        'extract call key_values=%d input_tokens=%s output_tokens=%s',
        len(key_values),
        usage.get('input_tokens'),
        usage.get('output_tokens'),
    )
    # printed, since logging in the notebook kernel is dropped; the sandbox
    # task reads this line into the run's cost table
    print(
        f'💰 [extract] model={EXTRACT_MODEL} key_values={len(key_values)} '
        f'input_tokens={usage.get("input_tokens")} '
        f'output_tokens={usage.get("output_tokens")}'
    )
    # the reply as an Answers object; None when it did not match the shape
    answers = reply['parsed']
    if answers is None:
        log.warning('extract reply did not parse: %s', reply['parsing_error'])
        return rows

    # match each answer to its key value by the key value's number; the
    # first answer for a number counts
    answered_numbers: set[int] = set()
    for answer in answers.answers:
        # the number must point to one of the key values sent: 1 to n
        is_known = 1 <= answer.number <= len(rows)
        if not is_known or answer.number in answered_numbers:
            log.warning('extract answer number %d dropped', answer.number)
            continue
        answered_numbers.add(answer.number)
        row = rows[answer.number - 1]
        # copy each found value and its URL into the key value's row,
        # skipping empty values and names that are not values to find
        for found in answer.values:
            if found.name in extract_instructions and found.value:
                row[found.name] = found.value
                row[f'{found.name}_url'] = found.url
    return rows


def _extract_values_from_top_page(
    llm: ChatAnthropic,
    key_columns: list[str],
    key_values: list[dict[str, Any]],
    url: str,
    extract_instructions: dict[str, str],
) -> list[dict[str, Any]]:
    """Open one of a search's top results and find the values its
    snippets lacked.

    Reads only the first FALLBACK_PAGE_CHARS characters of the page.

    Args:
        llm: The extract LLM.
        key_columns: The key column names, e.g. ["museum_name"].
        key_values: The key values still missing a value after the
            snippets were read, e.g. [{"museum_name": "Rijksmuseum"}].
        url: The URL of one of the search's top results, e.g.
            "https://en.wikipedia.org/wiki/Rijksmuseum".
        extract_instructions: What to find per target column, e.g.
            {"city": "City the museum is in"}.

    Returns:
        One row per key value, in order, as `_extract_values_from_pages`
        returns them; all values null when the page could not be opened.
        Example:
            [{"museum_name": "Rijksmuseum", "city": "Amsterdam",
              "city_url": "https://en.wikipedia.org/wiki/Rijksmuseum"}]
    """
    # the result's page text; no pages when it cannot be opened
    try:
        pages: list[Page] = open_page(url)
    except Exception as exc:
        log.warning('fallback could not open page %s: %s', url, exc)
        pages = []
    # with no pages the LLM is not called and every value stays null
    if not pages:
        return [
            {
                **key_value,
                **{name: None for name in extract_instructions},
                **{f'{name}_url': None for name in extract_instructions},
            }
            for key_value in key_values
        ]
    # the page opened is one Tavily page request; printed, since logging in
    # the notebook kernel is dropped, for the run's cost table
    print('💰 [fetch] source_type=page requests=1')
    # keep only the top of the page, where facts about one entity sit
    top_of_page: Page = {
        **pages[0],
        'text': pages[0]['text'][:FALLBACK_PAGE_CHARS],
    }
    return _extract_values_from_pages(
        llm, key_columns, key_values, [top_of_page], extract_instructions
    )


def _fill_empty_values_from_top_pages(
    llm: ChatAnthropic,
    key_columns: list[str],
    rows_per_call: list[list[dict[str, Any]]],
    call_pages: list[list[Page]],
    extract_instructions: dict[str, str],
    page_reads_left: int,
) -> list[list[dict[str, Any]]]:
    """Fill the empty values the search snippets did not hold.

    For each search call with an empty value left, reads the top of its
    top results' pages in order and asks again for the rows with an empty
    value; the next result's page is read only when the pages before it
    left a value empty. Fills only the empty values; values already found
    are kept. Makes at most `page_reads_left` page reads.

    Args:
        llm: The extract LLM.
        key_columns: The key column names, e.g. ["museum_name"].
        rows_per_call: The results table from the first round, one list
            of rows per call, e.g. [[{"museum_name": "Rijksmuseum",
            "city": None, "city_url": None}]].
        call_pages: A list of lists of page objects. A search call's list
            holds up to 3 pages, one per search result, with the result's
            snippet as text. A page or API call's list holds 1 page with
            its full text.
        extract_instructions: What to find per target column, e.g.
            {"city": "City the museum is in"}.
        page_reads_left: The page reads the step may still make.

    Returns:
        The rows of `rows_per_call` with the values the pages held filled
        in, e.g. [[{"museum_name": "Rijksmuseum", "city": "Amsterdam",
        "city_url": "https://en.wikipedia.org/wiki/Rijksmuseum"}]].
    """
    value_names = list(extract_instructions)

    for page_index in range(SEARCH_RESULTS):
        page_reads = []
        # go through each call's rows and pages, and add every search with
        # rows still missing a value to this round's page reads, e.g. in the
        # first round each such search's first page
        for rows, pages in zip(rows_per_call, call_pages):
            empty_rows = [
                row
                for row in rows
                if any(row[name] is None for name in value_names)
            ]
            is_search = not pages[0]['has_page_text']
            if is_search and empty_rows and page_index < len(pages):
                page_reads.append((empty_rows, pages[page_index]['url']))

        if len(page_reads) > page_reads_left:
            log.warning(
                'web lookup skips %d fallbacks over the page read cap',
                len(page_reads) - page_reads_left,
            )
        # cut the list to the page reads left
        page_reads = page_reads[:page_reads_left]
        # subtract this round's page reads from the reads left, e.g. 12 - 2
        page_reads_left -= len(page_reads)
        if not page_reads:
            return rows_per_call

        # open this round's pages at once and ask the extract LLM for the
        # values of each page's empty rows, e.g. each search's first page in
        # the first round
        with ContextThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            pending_reads = [
                pool.submit(
                    _extract_values_from_top_page,
                    llm,
                    key_columns,
                    [
                        {column: row[column] for column in key_columns}
                        for row in empty_rows
                    ],
                    url,
                    extract_instructions,
                )
                for empty_rows, url in page_reads
            ]
            found_rows_per_read = [call.result() for call in pending_reads]

        # pair each page read's empty rows with the rows the LLM found for
        # them, and fill each empty value with the found value and its URL
        for (empty_rows, _url), found_rows in zip(
            page_reads, found_rows_per_read
        ):
            # the rows are the same objects as in rows_per_call, so this sets
            # each still empty value there to the found value and the URL of
            # the page that held it, e.g. "ticker" None to "WHR"
            for row, found_row in zip(empty_rows, found_rows):
                for name in value_names:
                    if row[name] is None and found_row[name] is not None:
                        row[name] = found_row[name]
                        row[f'{name}_url'] = found_row[f'{name}_url']
    return rows_per_call


def extract(
    fetched: pl.LazyFrame,
    extract_instructions: dict[str, str],
) -> pl.LazyFrame:
    """Find the missing values for each key value in the fetched pages.

    Makes one extract LLM call per request, answering every key value
    that shares the request's pages, in groups of at most
    KEY_VALUES_EXTRACTED_PER_CALL. Key values whose request returned no
    pages stay
    null. A search's key values still null after its snippets are asked
    again on the top of its top results' pages, one result after the
    other until the values are found. At most MAX_PAGE_READS
    calls read full page text; the key values of the rest stay null.

    Args:
        fetched: The output of `fetch`: the key columns, `request` and
            `pages`.
        extract_instructions: What to find per target column, e.g.
            {"director": "Director of the film, full name, e.g. Greta
            Gerwig"}.

    Returns:
        One row per key value with its key columns and, per target
        column, the found value (a string) and the URL of the page that
        states it, null when not found. Example:
            film_title | release_year | director      | director_url
            Barbie     | 2023         | Greta Gerwig  | https://...
            Dune       | 1984         | None          | None
    """
    fetched_df = fetched.collect()
    # the key columns are every column fetch added besides request, pages
    # and the key value's empty cell count
    key_columns = [
        column
        for column in fetched_df.columns
        if column not in ('request', 'pages', MISSING_CELLS_COLUMN)
    ]
    value_names = list(extract_instructions)
    # null values and URLs, for key values nothing is found for, e.g.
    # {"director": None, "director_url": None}
    null_values = {
        **{name: None for name in value_names},
        **{f'{name}_url': None for name in value_names},
    }

    # one group per request: the key values sharing it and its pages, e.g.
    # request "Dune director" | key_values [{"film_title": "Dune"}] | pages
    # [{url, text, has_page_text}]; a list page request holds many key values
    request_groups = fetched_df.group_by('request', maintain_order=True).agg(
        pl.struct(key_columns).alias('key_values'),
        pl.col(MISSING_CELLS_COLUMN).alias('missing_cells'),
        pl.col('pages').first(),
    )

    # split each group into calls of at most KEY_VALUES_EXTRACTED_PER_CALL
    # key values; key values of a request without pages get null rows
    # per call, the key values it answers: [[{"film_title": "Dune"}], ...]
    call_key_values: list[list[dict[str, Any]]] = []
    # per call, the pages it reads: [[{"url": ..., "text": ...}], ...]
    call_pages: list[list[Page]] = []
    # the output rows of key values no call is made for, all values null:
    # [{"film_title": "Dune", "director": None, "director_url": None}]
    rows_without_pages: list[dict[str, Any]] = []
    # calls on full page text made and skipped over MAX_PAGE_READS; calls
    # on search snippets do not count
    page_reads = 0
    skipped_page_reads = 0
    # the empty target cells of the key values the skipped page reads leave
    cells_over_limit = 0
    for group in request_groups.iter_rows(named=True):
        if not group['pages']:
            # the request returned no pages: add a null row per key value
            rows_without_pages.extend(
                {**key_value, **null_values}
                for key_value in group['key_values']
            )
            continue
        # True for a page or API response, False for search snippets
        reads_page_text = group['pages'][0]['has_page_text']
        for start in range(
            0, len(group['key_values']), KEY_VALUES_EXTRACTED_PER_CALL
        ):
            # the key values this call answers, e.g. [{"film_title": "Dune"}]
            batch = group['key_values'][
                start : start + KEY_VALUES_EXTRACTED_PER_CALL
            ]
            # a page read over the cap is skipped: its key values get null
            # rows, as when a request returned no pages
            if reads_page_text and page_reads == MAX_PAGE_READS:
                skipped_page_reads += 1
                cells_over_limit += sum(
                    group['missing_cells'][
                        start : start + KEY_VALUES_EXTRACTED_PER_CALL
                    ]
                )
                rows_without_pages.extend(
                    {**key_value, **null_values} for key_value in batch
                )
                continue
            if reads_page_text:
                page_reads += 1
            call_key_values.append(batch)
            call_pages.append(group['pages'])
    if skipped_page_reads:
        log.warning(
            'web lookup skips %d page reads over the cap of %d',
            skipped_page_reads,
            MAX_PAGE_READS,
        )
        # printed for the run's record of what the limit left empty, e.g.
        # "📏 [web lookup] limit=page_reads cells_over_limit=8"
        print(
            '📏 [web lookup] limit=page_reads '
            f'cells_over_limit={cells_over_limit}'
        )

    trace_parent = os.environ.get('NOTEBOOK_TRACE_PARENT')
    try:
        with tracing_context(
            parent=json.loads(trace_parent) if trace_parent else None
        ):
            llm = ChatAnthropic(  # type: ignore[call-arg]
                model=EXTRACT_MODEL, temperature=0.0, max_retries=3
            )
            # run the calls MAX_WORKERS at a time
            with ContextThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                # start one call per group of key values sharing pages
                pending_calls = [
                    pool.submit(
                        _extract_values_from_pages,
                        llm,
                        key_columns,
                        key_values,
                        pages,
                        extract_instructions,
                    )
                    for key_values, pages in zip(call_key_values, call_pages)
                ]
                # wait for each call and collect its rows, in call order
                rows_per_call = [call.result() for call in pending_calls]

            # fill the empty values the snippets did not hold by reading 1 to
            # 3 of a search's result pages in order, stopping at the first
            # page that holds them, within the page reads left
            rows_per_call = _fill_empty_values_from_top_pages(
                llm,
                key_columns,
                rows_per_call,
                call_pages,
                extract_instructions,
                MAX_PAGE_READS - page_reads,
            )
    finally:
        wait_for_all_tracers()

    # output column types: key columns as in fetched, so the join onto the
    # target matches; values and URLs as strings, e.g.
    # {"release_year": Int64, "director": String, "director_url": String}
    schema = {column: fetched_df.schema[column] for column in key_columns}
    for name in value_names:
        schema[name] = pl.Utf8()
        schema[f'{name}_url'] = pl.Utf8()

    # one table of all key values
    all_rows = [row for rows in rows_per_call for row in rows]
    return pl.DataFrame(all_rows + rows_without_pages, schema=schema).lazy()
