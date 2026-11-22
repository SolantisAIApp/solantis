"""The check a target lookup step runs before the planner plans it."""

import json
from typing import Annotated, Any, Optional

import polars as pl
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.tools.exploration_tools import _pick_random_rows
from solantis_mvp.worker.tools.step_checks.shared import (
    CHECK_EXAMPLE_ROW_COUNT,
    MAX_DISAGREEING_EXAMPLE_ROWS,
    _add_passed_check_statuses_to_reply,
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

# why a missing cell stays empty after the lookup, checked in the same way
LOOKUP_NOT_FILLED_CAUSES = (
    'target key empty',
    'no other row with the same key has a value',
    'other rows with the same key disagree',
)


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
    is_filled_exprs: dict[str, pl.Expr] = {}
    cause_exprs: dict[str, pl.Expr] = {}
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
