"""The check a source join step runs before the planner plans it."""

import json
from typing import Annotated, Any, Optional

import polars as pl
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.source_profiling import scan_source_file
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.tools.exploration_tools import (
    _pick_random_rows,
    _resolve_source,
)
from solantis_mvp.worker.tools.step_checks.shared import (
    CHECK_EXAMPLE_ROW_COUNT,
    MAX_DISAGREEING_EXAMPLE_ROWS,
    _add_passed_check_statuses_to_reply,
    _build_match_check,
    _judge_step_check,
    _mark_estimated_columns,
    _mark_parent_fills,
    _pick_still_missing_rows,
    _read_parent_fills,
    _read_row_causes,
    _record_check_result,
    _write_fill_count_text,
    _write_known_values_text,
    compute_check_confidence,
)

# why a missing cell stays empty after the join, in the order they are
# checked, and a cell gets the first that applies so the counts never overlap
JOIN_NOT_FILLED_CAUSES = (
    'target key empty',
    'target key not in source',
    'matched source cell empty',
    'matched source rows disagree',
)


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
        source_lf.select(*source_key_exprs, *value_columns)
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
        fill_value: pl.Expr = pl.when(source_values == 1).then(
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
    is_filled_exprs: dict[str, pl.Expr] = {}
    cause_exprs: dict[str, pl.Expr] = {}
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
