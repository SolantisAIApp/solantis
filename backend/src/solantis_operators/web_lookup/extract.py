"""Read missing values out of fetched web pages."""

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional, cast

import polars as pl
from langchain_anthropic import ChatAnthropic
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

# small, fast model for reading values out of page text
EXTRACT_MODEL = 'claude-haiku-4-5-20251001'
# calls sent at the same time; the Anthropic rate limit is shared with the
# agents
MAX_WORKERS = 8
# most key values answered in one call, for pages many key values share
KEY_VALUES_PER_CALL = 50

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
    pages: list[dict[str, str]],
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


def _extract_values_from_pages(
    llm: ChatAnthropic,
    key_columns: list[str],
    key_values: list[dict[str, Any]],
    pages: list[dict[str, str]],
    extract_instructions: dict[str, str],
) -> list[dict[str, Any]]:
    """Call the extract LLM and map each key value to its found values.

    The task numbers the key values by their position in `key_values`
    (1, 2, ...), and the LLM answers each key value by that number.

    Args:
        llm: The extract LLM.
        key_columns: The key column names, e.g. ["ticker"].
        key_values: The key values to find values for, at most
            KEY_VALUES_PER_CALL, e.g. [{"ticker": "SAP"}].
        pages: The page texts to read, each with its URL.
        extract_instructions: What to find per target column, e.g.
            {"exchange": "Stock exchange the share is listed on"}.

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
            llm.with_structured_output(Answers, include_raw=True).invoke(
                [('system', SYSTEM_PROMPT), ('human', task)]
            ),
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


def extract(
    fetched: pl.LazyFrame,
    extract_instructions: dict[str, str],
) -> pl.LazyFrame:
    """Find the missing values for each key value in the fetched pages.

    Makes one extract LLM call per request, answering every key value
    that shares the request's pages, in groups of at most
    KEY_VALUES_PER_CALL. Key values whose request returned no pages stay
    null.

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
    # the key columns are every column fetch added besides request and pages
    key_columns = [
        column
        for column in fetched_df.columns
        if column not in ('request', 'pages')
    ]
    value_names = list(extract_instructions)

    # one group per request: the key values sharing it and its pages
    request_groups = fetched_df.group_by('request', maintain_order=True).agg(
        pl.struct(key_columns).alias('key_values'),
        pl.col('pages').first(),
    )

    # split each group into calls of at most KEY_VALUES_PER_CALL key
    # values; key values of a request without pages get null rows
    call_key_values: list[list[dict[str, Any]]] = []
    call_pages: list[list[dict[str, str]]] = []
    rows_without_pages: list[dict[str, Any]] = []
    for group in request_groups.iter_rows(named=True):
        if not group['pages']:
            rows_without_pages.extend(
                {
                    **key_value,
                    **{name: None for name in value_names},
                    **{f'{name}_url': None for name in value_names},
                }
                for key_value in group['key_values']
            )
            continue
        for start in range(0, len(group['key_values']), KEY_VALUES_PER_CALL):
            call_key_values.append(
                group['key_values'][start : start + KEY_VALUES_PER_CALL]
            )
            call_pages.append(group['pages'])

    llm = ChatAnthropic(  # type: ignore[call-arg]
        model=EXTRACT_MODEL, temperature=0.0, max_retries=3
    )
    # run the calls MAX_WORKERS at a time
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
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
