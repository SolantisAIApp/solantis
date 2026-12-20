"""The check a web lookup step runs before the planner plans it."""

import contextlib
import io
import json
import string
from typing import Annotated, Any, Optional

import polars as pl
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.helpers.cost_and_runtime import (
    add_web_search_cost_to_trace,
    count_tavily_credits,
    find_notebook_costs,
    record_notebook_costs,
)
from solantis_mvp.worker.tools.step_checks.shared import (
    CHECK_EXAMPLE_ROW_COUNT,
    MAX_DISAGREEING_EXAMPLE_ROWS,
    _add_passed_check_statuses_to_reply,
    _build_match_check,
    _join_step_ids,
    _judge_step_check,
    _mark_estimated_columns,
    _mark_parent_fills,
    _pick_rows_column_by_column,
    _read_parent_fills,
    _read_row_causes,
    _record_check_result,
    _sends_one_request,
    compute_check_confidence,
)
from solantis_operators.shared.fill import _cast_to_column
from solantis_operators.web_lookup.extract import (
    KEY_VALUES_EXTRACTED_PER_CALL,
    MAX_PAGE_READS,
    extract,
)
from solantis_operators.web_lookup.fetch import (
    DEFAULT_MAX_WEB_REQUESTS,
    SourceType,
    _check_request_template,
    fetch,
)

# missing keys and known keys tested on a source with one request per key,
# so a check costs about $0.19 and still tells a good source from a poor one
WEB_SAMPLE_KEY_COUNT = 8
# missing keys and known keys read from a fixed page, one extract call each;
# up to this many missing keys the counts are exact
FIXED_PAGE_KEY_COUNT = KEY_VALUES_EXTRACTED_PER_CALL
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
# NOTE: the planner prompt v13 states the same 20 in "Picking good web
# sources"; change it there too. The number follows the cost and the
# request cap of today's search and extract; once the operator is
# optimized, the goal is to raise it
REQUEST_NUDGE_COUNT = 20
# why a missing cell stays empty after the web lookup, checked in the same
# way; the first four need no request, the last two come from the requests
WEB_NOT_FILLED_CAUSES = (
    'row excluded by step filter',
    'target key empty',
    'over web request limit',
    'over page read limit',
    'no web page returned',
    'value not found in web source',
)
# how the user and the planner agent read each web limit, e.g. "the limit
# of 100 web requests"
WEB_LIMIT_TEXTS = {
    'web_requests': f'{DEFAULT_MAX_WEB_REQUESTS} web requests',
    'page_reads': f'{MAX_PAGE_READS} page reads',
}
# each web limit's cause with its text, e.g. {"over web request limit":
# "100 web requests"}
WEB_LIMIT_NAMES = {
    'over web request limit': WEB_LIMIT_TEXTS['web_requests'],
    'over page read limit': WEB_LIMIT_TEXTS['page_reads'],
}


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

    # the filter picks which rows the source can answer, so it never uses a
    # column the step fills, and names values the data has
    for name, values in rows_covered.items():
        if name in target_columns:
            return (
                f'The filter column {name!r} you gave in rows_covered is a '
                'target column of this step. Filter the rows by a column the '
                'step does not fill.'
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


def _mark_keys_over_web_limits(
    keys_df: pl.DataFrame,
    target_columns: list[str],
    source_type: SourceType,
    request_template: str,
) -> pl.DataFrame:
    """Mark the keys a web lookup step leaves empty at one of its limits.

    Orders the keys the way the step's fetch sends their requests, by the
    first target row with a missing cell. Keys past the step's most web
    requests are over the web request limit. For a page or API source,
    each request's keys are read in groups, one page read per group, the
    way extract reads them, and keys past the step's most page reads are
    over the page read limit, which they reach first.

    Args:
        keys_df: The rows to look up grouped by key, from
            `_group_target_by_web_key`.
        target_columns: The target columns the step fills, e.g.
            ["elevation_m"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL with key column names in
            braces, e.g. "{iata_code} airport elevation".

    Returns:
        keys_df with `__over_limit`, the cause of a key past a limit,
        "over web request limit" or "over page read limit", and null for
        every other key.
    """
    numbered_keys_df = keys_df.with_row_index('__key_number')
    placeholder_columns = list(
        dict.fromkeys(
            placeholder
            for _, placeholder, _, _ in string.Formatter().parse(
                request_template
            )
            if placeholder
        )
    )
    # the first target row with a missing cell, which orders the requests
    first_missing_row = pl.min_horizontal(
        pl.col(f'__missing_ids_{column}').list.min()
        for column in target_columns
    )
    # what tells one request from another: the values of the columns in
    # braces, the same for every key without them, and the row for a key a
    # parent fills, which gets a request of its own
    if placeholder_columns:
        existing_key_request = pl.concat_str(
            [pl.col(column).cast(pl.String) for column in placeholder_columns],
            separator='\x1f',
        )
    else:
        existing_key_request = pl.lit('')
    request = (
        pl.when(pl.col('__key_filled_by_parent'))
        .then(pl.format('parent {}', first_missing_row))
        .otherwise(existing_key_request)
    )
    ordered_keys_df = (
        numbered_keys_df.filter(
            pl.any_horizontal(
                pl.col(f'__missing_count_{column}') > 0
                for column in target_columns
            )
        )
        .with_columns(
            first_missing_row.alias('__first_missing_row'),
            request.alias('__request'),
        )
        .sort('__first_missing_row')
    )
    # one row per request in the order fetch sends them, with its number
    # and the page reads of the requests before it; a search reads its
    # snippets, which are no page reads
    reads_page_text = source_type in ('page', 'api')
    requests_df = (
        ordered_keys_df.group_by('__request', maintain_order=True)
        .agg(pl.len().alias('__key_count'))
        .with_row_index('__request_number')
        # a request's page reads, one per group of keys, e.g. 2 for 60 keys
        .with_columns(
            (pl.col('__key_count') / KEY_VALUES_EXTRACTED_PER_CALL)
            .ceil()
            .cast(pl.Int64)
            .alias('__reads')
        )
        .with_columns(
            (pl.col('__reads').cum_sum() - pl.col('__reads')).alias(
                '__reads_before'
            )
        )
    )
    # per key its request's number and the number of the page read that
    # reads it, counting from 0
    read_number = pl.col('__reads_before') + (
        pl.int_range(pl.len()).over('__request')
        // KEY_VALUES_EXTRACTED_PER_CALL
    )
    over_page_reads = pl.lit(reads_page_text) & (read_number >= MAX_PAGE_READS)
    over_requests = pl.col('__request_number') >= DEFAULT_MAX_WEB_REQUESTS
    over_limit_df = ordered_keys_df.join(
        requests_df, on='__request', how='left', maintain_order='left'
    ).select(
        '__key_number',
        pl.when(over_page_reads)
        .then(pl.lit('over page read limit'))
        .when(over_requests)
        .then(pl.lit('over web request limit'))
        .alias('__over_limit'),
    )
    marked_keys_df = (
        numbered_keys_df.join(over_limit_df, on='__key_number', how='left')
        .sort('__key_number')
        .drop('__key_number')
    )
    return marked_keys_df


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
            & ~pl.col('__key_filled_by_parent')
            # a key past a web limit is never looked up by the step
            & pl.col('__over_limit').is_null(),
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
    exact_cause_exprs: dict[str, pl.Expr] = {}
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
            pl.col(column), pl.String(), target_schema[column]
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
        # included, and the cells of the keys past a web limit, which the
        # step never looks up
        has_missing_cell = pl.col(missing_count_column_name) > 0
        target_keys_df = keys_df.filter(
            has_missing_cell, pl.col('__over_limit').is_null()
        )
        over_limit_cells = {
            cause: int(
                keys_df.filter(
                    has_missing_cell, pl.col('__over_limit') == cause
                )[missing_count_column_name].sum()
            )
            for cause in WEB_LIMIT_NAMES
        }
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
        target_requested_cells = int(
            target_keys_df[missing_count_column_name].sum()
        )
        # the found sample keys' cells, exact, and the untested keys' cells
        # that count as filled, an estimate
        target_filled_cells = int(
            sample_found_keys_df[missing_count_column_name].sum()
        ) + int(target_untested_keys_filled_df[missing_count_column_name].sum())
        # the filled cells whose key a parent fills, so they wait for it
        target_filled_using_parent_values_cells = int(
            target_untested_keys_filled_df.filter(
                pl.col('__key_filled_by_parent')
            )[missing_count_column_name].sum()
        )
        # the sample cells the web found no value for, and those of them
        # whose request returned no page
        sample_failed_cells = int(
            sample_keys_df.filter(pl.col('__found').is_null())[
                missing_count_column_name
            ].sum()
        )
        sample_no_page_cells = int(
            sample_keys_df.filter(~pl.col('__page_returned'))[
                missing_count_column_name
            ].sum()
        )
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
            **over_limit_cells,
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
        # the missing cells past a web limit, per limit, e.g. {"over web
        # request limit": 50}
        over_limit_counts = {
            cause: causes[cause] for cause in WEB_LIMIT_NAMES if cause in causes
        }
        # the missing cells under the keys the step looks up, so without
        # the cells outside the filter, those with an empty key and those
        # past a web limit
        looked_up_count = (
            column_result['missing']
            - causes.get('row excluded by step filter', 0)
            - empty_key_count
            - sum(over_limit_counts.values())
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
        for cause, over_limit_count in over_limit_counts.items():
            missing_lines.append(
                f'{over_limit_count:,} cells are over the limit of '
                f'{WEB_LIMIT_NAMES[cause]} and will stay empty.'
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
                    pl.String(),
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
    # the filter columns that are not key columns, which the rows show
    # already, so a key used as a filter is selected once
    filter_columns = [
        column for column in rows_covered if column not in key_columns
    ]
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
            web_values: dict[str, Any] = {}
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
    # the keys past the step's web request or page read limit, which stay
    # empty, marked in __over_limit
    keys_df = _mark_keys_over_web_limits(
        keys_df, target_columns, source_type, request_template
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
    printed_costs = io.StringIO()
    try:
        # the lookup prints its LLM calls and web requests, as it does in a
        # notebook; read here, also when it fails, they go to the planner's
        # row of the run's cost table
        with contextlib.redirect_stdout(printed_costs):
            missing_found_lf, known_found_lf = _look_up_web_test_keys(
                missing_keys_df,
                known_keys_df,
                key_columns,
                target_columns,
                source_type,
                request_template,
                extract_instructions,
            )
    finally:
        print(printed_costs.getvalue(), end='')
        lookup_costs = find_notebook_costs(printed_costs.getvalue())
        record_notebook_costs('planner', lookup_costs)
        add_web_search_cost_to_trace(count_tavily_credits(lookup_costs))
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
        web_requests=request_count,
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)
