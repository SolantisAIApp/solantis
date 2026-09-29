"""Test a web lookup spec on a few rows of the target."""

from typing import Any

import polars as pl

from solantis_operators.web_lookup.extract import extract
from solantis_operators.web_lookup.fetch import Page, SourceType, fetch

# rows picked per kind: rows with known values, rows with missing values
SPOT_CHECK_ROWS = 3
# characters of a request's first page shown when nothing was found
EXCERPT_CHARS = 1_000


def _pick_spot_check_rows(
    target: pl.LazyFrame,
    key_columns: list[str],
    target_columns: list[str],
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Pick random rows with known values and rows with missing values.

    Only rows with a value in every key column are picked, since only
    those can be looked up.

    Args:
        target: The target dataset.
        key_columns: The columns holding each row's key value, e.g.
            ["museum_name"].
        target_columns: The columns the spec fills, e.g. ["city"].

    Returns:
        Two separate tables, both with only the key and target columns.
        First, up to SPOT_CHECK_ROWS known rows, whose target columns all
        hold values. Second, up to SPOT_CHECK_ROWS missing rows, with a
        missing target value. Example:
            known rows:
                museum_name | city
                Rijksmuseum | Amsterdam
                Louvre      | Paris
            missing rows:
                museum_name | city
                Prado       | null
    """
    # read only the key and target columns, of rows with a full key value
    candidate_rows = (
        target.select([*key_columns, *target_columns])
        .drop_nulls(key_columns)
        .collect()
    )
    known_rows = candidate_rows.filter(
        pl.all_horizontal(pl.col(target_columns).is_not_null())
    )
    missing_rows = candidate_rows.filter(
        pl.any_horizontal(pl.col(target_columns).is_null())
    )
    return (
        known_rows.sample(min(SPOT_CHECK_ROWS, known_rows.height)),
        missing_rows.sample(min(SPOT_CHECK_ROWS, missing_rows.height)),
    )


def _get_key_value(row: dict[str, Any], key_columns: list[str]) -> tuple:
    """Get a row's key value, for looking up what was found for it.

    Args:
        row: One row, e.g. {"museum_name": "Rijksmuseum", "city": None}.
        key_columns: The key columns, e.g. ["museum_name"].

    Returns:
        The row's value in each key column, in key column order. One key
        column gives a one-item tuple, e.g. ("Rijksmuseum",); two give
        e.g. ("Acme", date(2019, 3, 1)).
    """
    return tuple(row[column] for column in key_columns)


def _build_test_row_report(
    test_row: dict[str, Any],
    found_row: dict[str, Any],
    pages: list[Page],
    key_columns: list[str],
    target_columns: list[str],
    is_known_row: bool,
) -> dict[str, Any]:
    """Build the spot check report for one test row.

    The report shows what the spec found for the row and, for a known
    row, the actual values to compare with.

    Args:
        test_row: The picked row with its actual target values.
        found_row: The row `extract` returned for the test row's key
            value, holding the found value and URL per target column.
        pages: The pages fetched for the test row's key value.
        key_columns: The key columns, e.g. ["museum_name"].
        target_columns: The columns the spec fills, e.g. ["city"].
        is_known_row: True for a known row, whose actual values are
            shown; False for a missing row, which has none.

    Returns:
        The key value, the actual values (known rows only), the found
        values and their URLs. When nothing was found, also the start of
        the first page that came back. Example:
            {"key_value": {"museum_name": "Rijksmuseum"},
             "actual": {"city": "Amsterdam"},
             "found": {"city": "Amsterdam"},
             "urls": {"city": "https://www.rijksmuseum.nl/en/visit"}}
    """
    # the key value that was looked up, e.g. {"museum_name": "Rijksmuseum"}
    row_report: dict[str, Any] = {
        'key_value': {column: test_row[column] for column in key_columns}
    }
    # a known row's true values, e.g. {"city": "Amsterdam"}
    if is_known_row:
        row_report['actual'] = {
            column: test_row[column] for column in target_columns
        }
    # the values the spec found, e.g. {"city": "Amsterdam"}
    row_report['found'] = {
        column: found_row.get(column) for column in target_columns
    }
    # the page each found value came from, e.g. {"city": "https://..."}
    row_report['urls'] = {
        column: found_row.get(f'{column}_url') for column in target_columns
    }

    # when nothing was found, show what came back, which tells a wrong
    # page from an instruction that misses the value
    if all(value is None for value in row_report['found'].values()):
        row_report['page_excerpt'] = (
            pages[0]['text'][:EXCERPT_CHARS] if pages else 'no page returned'
        )
    return row_report


def spot_check(
    target: pl.LazyFrame,
    key_columns: list[str],
    source_type: SourceType,
    request_template: str,
    extract_instructions: dict[str, str],
) -> dict[str, list[dict[str, Any]]]:
    """Test a web lookup spec on a few known and missing rows.

    Picks up to SPOT_CHECK_ROWS known rows and SPOT_CHECK_ROWS missing
    rows, hides the known rows' values and runs `fetch` and `extract` on
    all of them. The values found for known rows can then be compared
    with their actual values.

    Args:
        target: The target dataset.
        key_columns: The columns holding each row's key value, e.g.
            ["museum_name"].
        source_type: "api", "page" or "search".
        request_template: The search query or URL with key column names
            in braces, e.g. "{museum_name} museum city".
        extract_instructions: What to find per target column, e.g.
            {"city": "City the museum is in, e.g. Madrid"}.

    Returns:
        One report per test row, split into known and missing rows.
        Example:
            {"known_rows": [{"key_value": {"museum_name": "Rijksmuseum"},
                             "actual": {"city": "Amsterdam"},
                             "found": {"city": "Amsterdam"},
                             "urls": {"city": "https://..."}}],
             "missing_rows": [{"key_value": {"museum_name": "Prado"},
                               "found": {"city": null},
                               "urls": {"city": null},
                               "page_excerpt": "..."}]}
    """
    # the target columns are the keys of extract_instructions, e.g.
    # {"city": "City the museum is in"} gives ["city"]
    target_columns = list(extract_instructions)
    known_rows, missing_rows = _pick_spot_check_rows(
        target, key_columns, target_columns
    )

    # hide the known rows' values, so the lookup treats them as missing
    hidden_known_rows = known_rows.with_columns(
        pl.lit(None, dtype=known_rows.schema[column]).alias(column)
        for column in target_columns
    )
    test_rows = pl.concat([hidden_known_rows, missing_rows])

    # run fetch and extract exactly as a step's notebook will, so the check
    # tests the same requests and the same reading of the pages
    fetched = fetch(
        test_rows, target_columns, key_columns, source_type, request_template
    ).collect()
    found = extract(fetched.lazy(), extract_instructions).collect()

    # what extract found per key value, to match each picked row to it:
    # {(key_1_value, key_2_value): {key_1: key_1_value, key_2: key_2_value,
    #  target: found_value, target_url: page_url}}
    found_by_key_value = {
        _get_key_value(row, key_columns): row
        for row in found.iter_rows(named=True)
    }
    # the pages fetched per key value, for the excerpt when nothing was
    # found: {(key_1_value, key_2_value): [{url: page_url, text: page_text}]}
    pages_by_key_value = {
        _get_key_value(row, key_columns): row['pages']
        for row in fetched.iter_rows(named=True)
    }

    # the two kinds of test rows: the report key they go under, the
    # picked rows, and whether their actual values are shown
    row_groups = (
        ('known_rows', known_rows, True),
        ('missing_rows', missing_rows, False),
    )
    report: dict[str, list[dict[str, Any]]] = {
        'known_rows': [],
        'missing_rows': [],
    }
    for report_key, picked_rows, is_known_row in row_groups:
        for test_row in picked_rows.iter_rows(named=True):
            # the test row's key value, to find what was found and
            # fetched for it, e.g. ("Rijksmuseum",)
            key_value = _get_key_value(test_row, key_columns)
            report[report_key].append(
                _build_test_row_report(
                    # the picked row, with its actual values
                    test_row,
                    # its found values and URLs; empty if none
                    found_by_key_value.get(key_value, {}),
                    # its fetched pages; empty if the request failed
                    pages_by_key_value.get(key_value, []),
                    key_columns,
                    target_columns,
                    # known rows show their actual values
                    is_known_row,
                )
            )
    return report
