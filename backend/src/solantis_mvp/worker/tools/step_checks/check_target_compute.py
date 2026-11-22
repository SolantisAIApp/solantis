"""The check a target compute step runs before the planner plans it."""

import json
from typing import Annotated, Any, Optional

import polars as pl
from langchain_core.tools import InjectedToolArg, tool

from solantis_mvp.worker.tools.step_checks.shared import (
    CHECK_EXAMPLE_ROW_COUNT,
    MAX_DISAGREEING_EXAMPLE_ROWS,
    _add_passed_check_statuses_to_reply,
    _build_match_check,
    _judge_step_check,
    _mark_estimated_columns,
    _mark_parent_fills,
    _pick_rows_column_by_column,
    _pick_still_missing_rows,
    _read_parent_fills,
    _read_row_causes,
    _record_check_result,
    _write_fill_count_text,
    _write_known_values_text,
    compute_check_confidence,
)

# why a missing cell stays empty after the target compute step, checked in
# the same way
COMPUTE_NOT_FILLED_CAUSES = (
    'formula input empty',
    'formula gives no value',
)


def _find_formula_problems(
    target_columns: list[str],
    formulas: dict[str, str],
    dataset_columns: Optional[list[str]],
) -> list[str]:
    """Find what is wrong with a target compute step's formulas.

    Used by the plan validator and by check_target_compute_step, so the
    planner gets the same sentence for a formula in either place.

    Args:
        target_columns: The step's target columns, e.g. ["bmi"].
        formulas: One SQL expression per target column, e.g. {"bmi":
            "weight_kg / (height_m * height_m)"}.
        dataset_columns: The target dataset's columns, or None to skip the
            check that a formula reads only columns of the dataset.

    Returns:
        One sentence per problem, or an empty list when every formula is
        valid, e.g. ["the formula for 'bmi' reads 'bmi', the column it
        fills. Compute it from other columns of the same row."].
    """
    # the formulas' keys are the columns they fill, compared as sets with
    # target_columns, so the order of the columns does not matter
    if set(formulas) != set(target_columns):
        return [
            'formulas holds one formula for each column in target_columns, '
            f'keyed by the column name. target_columns is '
            f'{sorted(target_columns)}, but formulas has keys '
            f'{sorted(formulas)}.'
        ]

    problems = []
    for target_column, formula_sql in formulas.items():
        try:
            # the columns the formula reads, e.g. ["weight_kg", "height_m"]
            formula_columns = pl.sql_expr(formula_sql).meta.root_names()
        except pl.exceptions.PolarsError as error:
            problems.append(
                f'the formula for {target_column!r} is not a valid SQL '
                f'expression. The parser says {str(error).splitlines()[0]}'
            )
            continue
        if not formula_columns:
            problems.append(
                f'the formula for {target_column!r} reads no column. Compute '
                'it from other columns of the same row.'
            )
        if dataset_columns is not None:
            unknown_columns = [
                column
                for column in formula_columns
                if column not in dataset_columns
            ]
            if unknown_columns:
                problems.append(
                    f'the formula for {target_column!r} reads '
                    f'{unknown_columns}, which are not in the target dataset. '
                    f'The dataset has the columns {dataset_columns}.'
                )
        # a formula reading its own column computes from the very value it
        # is meant to fill
        if target_column in formula_columns:
            problems.append(
                f'the formula for {target_column!r} reads {target_column!r}, '
                'the column it fills. Compute it from other columns of the '
                'same row.'
            )
        # a formula reading another column this step fills would read it
        # before the step fills it, so that formula belongs in a later step
        other_step_columns_read = [
            column
            for column in formula_columns
            if column in target_columns and column != target_column
        ]
        if other_step_columns_read:
            problems.append(
                f'the formula for {target_column!r} reads '
                f'{other_step_columns_read}, which this step also fills. '
                f'Compute {target_column!r} from other columns where you can. '
                f'When it needs {other_step_columns_read}, split them into two '
                f'steps. The first computes {other_step_columns_read}, and the '
                f'second computes {target_column!r} with the first in '
                'depends_on.'
            )
    return problems


def _build_has_value_check(
    value_expr: pl.Expr, value_dtype: pl.DataType
) -> pl.Expr:
    """Build an expression that is True for each row whose value is real.

    What counts as no value depends on the type. A null never is a value,
    blank text is a missing cell, and a NaN or an infinity is no number.

    Args:
        value_expr: A column or a formula, e.g. pl.col("unit_price") or
            pl.sql_expr("unit_price * quantity").
        value_dtype: Its type, e.g. pl.Float64.

    Returns:
        A True or False expression per row, e.g. False for null, "" and
        "  " in a text column, and for NaN and inf in a Float64 one.
    """
    has_value = value_expr.is_not_null()
    if value_dtype == pl.String:
        # blank text, e.g. "" or "  ", fills nothing, the same as a null
        has_value = has_value & (value_expr.str.strip_chars() != '')
    elif value_dtype.is_float():
        # a NaN or an infinity, e.g. from a division by zero, is no number;
        # is_finite is False for both
        has_value = has_value & value_expr.is_finite()
    # a null compared above gives null, which fill_null turns into False
    return has_value.fill_null(False)


def _build_formula_value_check(
    target_lf: pl.LazyFrame, formula_expr: pl.Expr
) -> pl.Expr:
    """Build the expression that is True in a row where a formula gives a
    value, so where every input column has a value and the result is one.

    Args:
        target_lf: The target dataset, for the column types.
        formula_expr: The formula, e.g. pl.sql_expr("unit_price *
            quantity").

    Returns:
        The expression, False in a row with an empty input or a result
        that is no value, such as a division by zero.
    """
    target_schema = target_lf.collect_schema()
    # True in a row where every column the formula reads holds a value,
    # e.g. both unit_price and quantity for "unit_price * quantity"
    inputs_have_values = pl.all_horizontal(
        _build_has_value_check(pl.col(name), target_schema[name])
        for name in dict.fromkeys(formula_expr.meta.root_names())
    )
    # the type of the formula's result, read from the query plan without
    # computing any value
    formula_dtype = target_lf.select(formula_expr).collect_schema().dtypes()[0]
    return inputs_have_values & _build_has_value_check(
        formula_expr, formula_dtype
    )


def _validate_check_target_compute_step_args(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
) -> Optional[str]:
    """Validate the arguments of a check_target_compute_step call against
    the data.

    Args:
        target_lf: The target dataset.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.

    Returns:
        The problems in one reply, e.g. "the formula for 'market_value'
        reads ['price'], which are not in the target dataset. ...", or None
        when the arguments fit the data.
    """
    if not target_columns:
        return 'target_columns needs at least one column.'
    target_names = [
        name
        for name in target_lf.collect_schema().names()
        if name != 'solantis_idx'
    ]
    for name in target_columns:
        if name not in target_names:
            return (
                f'Unknown target column {name!r}. The target has the columns '
                f'{target_names}.'
            )
    # the same formula checks the plan validator runs, so a formula gets the
    # same sentence here and in the plan. A list of sentences, one per
    # problem, e.g. ["the formula for 'x' reads no column. ..."], or []
    problems = _find_formula_problems(
        target_columns=target_columns,
        formulas=formulas,
        dataset_columns=target_names,
    )
    if problems:
        return ' '.join(problems)
    # a step whose columns hold no missing value has nothing to fill
    missing_count = (
        target_lf.select(
            pl.sum_horizontal(pl.col(target_columns).is_null().sum())
        )
        .collect()
        .item()
    )
    if missing_count == 0:
        return (
            f'No column in {target_columns} misses a value, so this step has '
            'nothing to fill.'
        )
    return None


def _count_target_compute_results(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, pl.Expr], dict[str, pl.Expr]]:
    """Count what a target compute step would fill, per column.

    Exact over every row of the target. Each missing cell is filled, or
    gets the first cause that applies, so filled and the causes add up to
    the column's missing cells. A cell the step's parents fill is not
    missing, and an input cell they fill counts as having a value.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag for every target and input column, from
            `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.

    Returns:
        Per target column its counts, with the causes and the empty inputs
        only when any. filled_using_parent_values and estimated are there only
        when some filled cells have an input a parent fills, which the
        formula cannot run on yet, so the count is an upper bound. Example:
            [{"column": "market_value", "missing": 5, "filled": 2,
              "filled_using_parent_values": 2, "cells_not_filled_count": 3,
              "causes": {"formula input empty": 3},
              "known_compared": 7, "known_agreeing": 7,
              "formula": "unit_price * quantity",
              "empty_inputs": {"unit_price": 2, "quantity": 1},
              "estimated": True}]
        And per target column the expression this function counts the
        cells the step fills with, True in a row where it fills the cell,
        for the check's record, e.g. {"market_value": <expression>}.
        And per target column the expression that gives the cause of each
        missing cell the step leaves empty, null in every other row, for
        the still-missing examples, e.g. {"market_value": <expression>}.

    Raises:
        polars.exceptions.PolarsError: When a formula cannot run on the
            data, e.g. one that multiplies text.
    """
    target_schema = target_lf.collect_schema()
    column_results = []
    is_filled_exprs: dict[str, pl.Expr] = {}
    cause_exprs: dict[str, pl.Expr] = {}
    for target_column in target_columns:
        formula_sql = formulas[target_column]
        formula_expr = pl.sql_expr(formula_sql)
        # the columns the formula reads, each once, e.g. ["unit_price",
        # "quantity"]
        input_columns = list(dict.fromkeys(formula_expr.meta.root_names()))
        # per input, True where it holds a value to compute with, or where a
        # parent step fills it
        input_has_value = {
            name: _build_has_value_check(pl.col(name), target_schema[name])
            | pl.col(f'__parent_filled_{name}')
            for name in input_columns
        }
        all_inputs_have_values = pl.all_horizontal(input_has_value.values())
        # True where an input's value comes from a parent, which does not
        # exist yet, so the formula cannot run on that row
        input_from_parent = pl.any_horizontal(
            pl.col(f'__parent_filled_{name}') for name in input_columns
        )
        # the type of the formula's result, read from the query plan
        # without computing any value, e.g. Float64 for unit_price * quantity
        formula_result_dtype = (
            target_lf.select(formula_expr).collect_schema().dtypes()[0]
        )
        # True in each row where the formula's result is a real value, e.g.
        # False where it divides by a quantity of 0
        formula_has_value = _build_has_value_check(
            formula_expr, formula_result_dtype
        )

        # each missing cell is filled or gets one cause, in this order. A cell
        # a parent fills is not missing for this step
        is_missing = pl.col(target_column).is_null() & ~pl.col(
            f'__parent_filled_{target_column}'
        )
        is_input_empty = is_missing & ~all_inputs_have_values
        # filled with an input a parent fills, an upper bound, since the
        # parent may fill fewer cells than its check claims once it runs
        is_filled_using_parent_values = (
            is_missing & all_inputs_have_values & input_from_parent
        )
        gives_no_value = (
            is_missing
            & all_inputs_have_values
            & ~input_from_parent
            & ~formula_has_value
        )
        is_filled = (
            is_missing
            & all_inputs_have_values
            & (input_from_parent | formula_has_value)
        )
        is_filled_exprs[target_column] = is_filled
        # the cause of a missing cell the step leaves empty, null elsewhere,
        # from the same two conditions the causes are counted with
        cause_exprs[target_column] = (
            pl.when(is_input_empty)
            .then(pl.lit('formula input empty'))
            .when(gives_no_value)
            .then(pl.lit('formula gives no value'))
        )
        # a known value is compared where the formula gives a value for it.
        # formula_has_value runs on the row's real values, so a row with an
        # input only a parent fills is never compared
        is_compared = (
            pl.col(target_column).is_not_null()
            & all_inputs_have_values
            & formula_has_value
        )
        # every count in one pass, e.g. {"missing": 5, "filled": 2, ...,
        # "__empty_unit_price": 2}
        counts = (
            target_lf.select(
                is_missing.sum().alias('missing'),
                is_filled.sum().alias('filled'),
                is_filled_using_parent_values.sum().alias(
                    'filled_using_parent_values'
                ),
                is_input_empty.sum().alias('formula input empty'),
                gives_no_value.sum().alias('formula gives no value'),
                is_compared.sum().alias('compared'),
                # for each column the formula reads, how many missing cells
                # have that column empty, as counts entries, e.g.
                # {"__empty_unit_price": 2, "__empty_quantity": 1}
                *[
                    (is_missing & ~has_value).sum().alias(f'__empty_{name}')
                    for name, has_value in input_has_value.items()
                ],
            )
            .collect()
            .row(0, named=True)
        )
        # the known values the formula reproduces, numbers at the column's
        # usual decimals and text exactly, the same comparison as the
        # other check tools; no compared row leaves nothing to agree
        agreeing_count = 0
        if counts['compared']:
            compared_lf = target_lf.filter(is_compared)
            # True in each compared row where the formula's value matches
            # the known one, summed below into the agreeing count
            agrees = _build_match_check(
                compared_lf, target_column, formula_expr
            )
            agreeing_count = compared_lf.select(agrees.sum()).collect().item()

        result: dict[str, Any] = {
            'column': target_column,
            'missing': counts['missing'],
            'filled': counts['filled'],
        }
        if counts['filled_using_parent_values']:
            result['filled_using_parent_values'] = counts[
                'filled_using_parent_values'
            ]
        result['cells_not_filled_count'] = counts['missing'] - counts['filled']
        # the column's count per cause, only the causes some cells have,
        # e.g. {"formula input empty": 3}
        causes = {
            cause: counts[cause]
            for cause in COMPUTE_NOT_FILLED_CAUSES
            if counts[cause]
        }
        if causes:
            result['causes'] = causes
        result['known_compared'] = counts['compared']
        result['known_agreeing'] = agreeing_count
        result['formula'] = formula_sql
        # per input, the missing cells where it is empty, for the summary
        empty_inputs = {
            name: counts[f'__empty_{name}']
            for name in input_columns
            if counts[f'__empty_{name}']
        }
        if empty_inputs:
            result['empty_inputs'] = empty_inputs
        # cells filled with an input a parent fills make the count an upper
        # bound, which the plan shows as "up to"
        if counts['filled_using_parent_values']:
            result['estimated'] = True
        column_results.append(result)
    return column_results, is_filled_exprs, cause_exprs


def _write_target_compute_summary(
    column_results: list[dict[str, Any]], depends_on: list[str]
) -> str:
    """Write what check_target_compute_step found, one line per target
    column.

    Args:
        column_results: The counts per target column, as
            `_count_target_compute_results` returns them.
        depends_on: The step's parents, named where a count depends on
            their fills, e.g. ["step_1", "step_2"], or [] without parents.

    Returns:
        The summary, e.g.
        "`market_value` = `unit_price * quantity`: 0 of 5 missing values
        would be filled. 5 left empty: formula input empty (`unit_price` empty
        in 2, `quantity` empty in 3). Known values: 7 of 7 agree.", or for
        a count that depends on parents "... up to 5 of 5 missing values
        would be filled; 5 depend on values that step_1 and step_2 fill.
        ..."
    """
    summary_lines = []
    for column_result in column_results:
        causes = column_result.get('causes', {})
        cause_texts = []
        input_empty_count = causes.get('formula input empty', 0)
        if input_empty_count:
            # which inputs are empty, with their counts, e.g. "`unit_price`
            # empty in 2, `quantity` empty in 3"; one cell can lack several
            # inputs, so these can add up to more than the cause's count
            inputs_text = ', '.join(
                f'`{name}` empty in {count:,}'
                for name, count in column_result.get('empty_inputs', {}).items()
            )
            cause_texts.append(
                f' {input_empty_count:,} left empty: formula input empty '
                f'({inputs_text}).'
            )
        no_value_count = causes.get('formula gives no value', 0)
        if no_value_count:
            cause_texts.append(
                f' {no_value_count:,} left empty: formula gives no value.'
            )
        # one line per column, with "up to 5 of 5 ...; 5 depend on values
        # that step_1 and step_2 fill" when parents fill some inputs
        summary_lines.append(
            f'`{column_result["column"]}` = `{column_result["formula"]}`: '
            f'{_write_fill_count_text(column_result, depends_on)}.'
            f'{"".join(cause_texts)} '
            f'{_write_known_values_text(column_result, "formula")}'
        )
    return '\n'.join(summary_lines)


def _build_target_compute_example(
    picked_row: dict[str, Any],
    formula_inputs: dict[str, list[str]],
    parent_steps: dict[str, list[str]],
) -> dict[str, dict[str, Any]]:
    """Build one example row of a target compute step for the planner.

    Args:
        picked_row: A row of the target, as `_pick_target_compute_examples`
            reads it, with per target column the formula's value in
            `__computed_<column>`, and the `__parent_filled_<column>` and
            `__filled_once_parents_<column>` flags it adds.
        formula_inputs: Per target column the columns its formula reads,
            e.g. {"market_value": ["unit_price", "quantity"]}.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"unit_price": ["step_1"]}.

    Returns:
        The row's inputs and target values, and per target column what its
        formula computes, null where it computes nothing, e.g.
        {"target": {"unit_price": 181.6, "quantity": 500.0,
        "market_value": None}, "computed": {"market_value": 90800.1}}. A
        cell a parent fills shows "<filled by step_1>" in target, and a
        value this step computes from it "<filled once step_1 fills
        unit_price>" in computed.
    """
    # per column a parent fills, the text its cells show, e.g. {"unit_price":
    # "<filled by step_1>"}, or "<filled by step_1 or step_2>" for two
    parent_markers = {
        column: f'<filled by {" or ".join(step_ids)}>'
        for column, step_ids in parent_steps.items()
    }
    # the columns the formulas read, each once, then the target columns,
    # e.g. ["unit_price", "quantity", "market_value"]
    shown_columns = []
    for column_inputs in formula_inputs.values():
        for input_column in column_inputs:
            if input_column not in shown_columns:
                shown_columns.append(input_column)
    shown_columns += list(formula_inputs)
    # each column's value in the row, or the parent's marker where a parent
    # fills the cell
    target_values = {
        column: (
            parent_markers[column]
            if picked_row[f'__parent_filled_{column}']
            else picked_row[column]
        )
        for column in shown_columns
    }
    computed_values = {}
    for target_column, column_inputs in formula_inputs.items():
        # the formula computes a value now
        if picked_row[f'__computed_{target_column}'] is not None:
            computed_values[target_column] = picked_row[
                f'__computed_{target_column}'
            ]
        # the formula computes it once the parents fill its inputs, e.g.
        # "<filled once step_1 fills unit_price and step_2 fills quantity>"
        elif picked_row[f'__filled_once_parents_{target_column}']:
            waits_for_text = ' and '.join(
                f'{" or ".join(parent_steps[input_column])} fills '
                f'{input_column}'
                for input_column in column_inputs
                if picked_row[f'__parent_filled_{input_column}']
            )
            computed_values[target_column] = f'<filled once {waits_for_text}>'
        # the formula gives no value in this row
        else:
            computed_values[target_column] = None
    return {'target': target_values, 'computed': computed_values}


def _pick_target_compute_examples(
    target_lf: pl.LazyFrame,
    target_columns: list[str],
    formulas: dict[str, str],
    parent_steps: dict[str, list[str]],
    cause_exprs: dict[str, pl.Expr],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick example rows of a target compute step for the planner.

    Args:
        target_lf: The target dataset, with a "__parent_filled_<column>"
            flag per target and formula input column, from
            `_mark_parent_fills`.
        target_columns: The target columns the step fills, e.g.
            ["market_value"].
        formulas: One SQL expression per target column, e.g.
            {"market_value": "unit_price * quantity"}.
        parent_steps: Per column the parent step_ids that fill it, e.g.
            {"unit_price": ["step_1"]}.
        cause_exprs: Per target column the expression that gives the cause
            of each missing cell the step leaves empty, null elsewhere, as
            `_count_target_compute_results` returns it.

    Returns:
        Up to 5 rows where a formula fills a missing value, those it
        computes now first, then those that need a parent's value first,
        each as `_build_target_compute_example` builds it. And up to
        5 rows where a formula computes a known value, those that disagree
        first, each as `_build_target_compute_example` builds it. And up
        to 5 rows the step leaves empty, built the same way with the cause
        per target column after the values.
    """
    target_schema = target_lf.collect_schema()
    # two columns per target column: __computed_<column>, the formula's
    # value where it gives one, and __filled_once_parents_<column>, True
    # in the cells it fills once its parents fill an input
    computed_exprs = []
    # per target column the columns its formula reads, e.g.
    # {"market_value": ["unit_price", "quantity"]}
    formula_inputs: dict[str, list[str]] = {}
    for target_column in target_columns:
        formula_expr = pl.sql_expr(formulas[target_column])
        formula_inputs[target_column] = list(
            dict.fromkeys(formula_expr.meta.root_names())
        )
        # the formula's value in each row where it gives one, and null where
        # an input is empty or the result is no value
        computed_exprs.append(
            pl.when(_build_formula_value_check(target_lf, formula_expr))
            .then(formula_expr)
            .alias(f'__computed_{target_column}')
        )
        # True in a missing cell whose inputs all have a value or get one
        # from a parent, with at least one from a parent, so this step
        # fills it once the parent has run
        inputs_have_values = pl.all_horizontal(
            _build_has_value_check(
                pl.col(input_column), target_schema[input_column]
            )
            | pl.col(f'__parent_filled_{input_column}')
            for input_column in formula_inputs[target_column]
        )
        input_from_parent = pl.any_horizontal(
            pl.col(f'__parent_filled_{input_column}')
            for input_column in formula_inputs[target_column]
        )
        computed_exprs.append(
            (
                pl.col(target_column).is_null()
                & ~pl.col(f'__parent_filled_{target_column}')
                & inputs_have_values
                & input_from_parent
            ).alias(f'__filled_once_parents_{target_column}')
        )
    # the columns all formulas read, each once, e.g. ["unit_price",
    # "quantity", "cost_basis"]
    formula_input_columns = list(
        dict.fromkeys(
            input_column
            for column_inputs in formula_inputs.values()
            for input_column in column_inputs
        )
    )
    # one row per target row with its id, the input columns, the target
    # columns, their parent flags and the two columns per target column
    # from above
    computed_lf = target_lf.select(
        'solantis_idx',
        *formula_input_columns,
        *target_columns,
        *[
            f'__parent_filled_{column}'
            for column in dict.fromkeys(
                [*formula_input_columns, *target_columns]
            )
        ],
        *computed_exprs,
    )

    # per column, a row that misses the column and gets a computed value,
    # leaving out the cells a parent fills, which this step never fills
    filled_conditions = [
        pl.col(target_column).is_null()
        & ~pl.col(f'__parent_filled_{target_column}')
        & pl.col(f'__computed_{target_column}').is_not_null()
        for target_column in target_columns
    ]
    # per column, a row this step fills once its parents fill an input,
    # read from the __filled_once_parents_<column> column added above
    filled_once_parents_filled = [
        pl.col(f'__filled_once_parents_{target_column}')
        for target_column in target_columns
    ]
    # per column, a row whose known value gets a computed value, and one
    # where they differ, using the same comparison as the counts
    compared_conditions = []
    disagreeing_conditions = []
    for target_column in target_columns:
        compared = (
            pl.col(target_column).is_not_null()
            & pl.col(f'__computed_{target_column}').is_not_null()
        )
        compared_rows_lf = computed_lf.filter(compared)
        if compared_rows_lf.select(pl.len()).collect().item():
            agrees = _build_match_check(
                compared_rows_lf,
                target_column,
                pl.col(f'__computed_{target_column}'),
            )
        # no known value gets a computed value in this column, so a
        # constant False, since there are no compared rows to read the
        # decimals from
        else:
            agrees = pl.lit(False)
        compared_conditions.append(compared)
        disagreeing_conditions.append(compared & ~agrees)
    # an agreeing example disagrees in no column, so no row is in both lists
    disagrees_anywhere = pl.any_horizontal(disagreeing_conditions)
    agreeing_conditions = [
        compared & ~disagrees_anywhere for compared in compared_conditions
    ]

    # only the rows that can be an example, in random order. An example
    # shows only the input and target columns, and the computed value
    # follows from the inputs, so rows that repeat them would look the same;
    # only the first is kept
    example_rows_df = (
        computed_lf.filter(
            pl.any_horizontal(
                [
                    *filled_conditions,
                    *filled_once_parents_filled,
                    *compared_conditions,
                ]
            )
        )
        .unique(
            subset=[*formula_input_columns, *target_columns],
            keep='first',
            maintain_order=True,
        )
        .collect()
        .sample(fraction=1.0, shuffle=True)
    )
    # up to five rows where the formula computes the missing value now,
    # taking the target columns in turn so each filled column shows, each a
    # dict of the row with its computed columns
    filled_rows = _pick_rows_column_by_column(
        example_rows_df, filled_conditions, CHECK_EXAMPLE_ROW_COUNT
    )
    picked_ids = [row['solantis_idx'] for row in filled_rows]
    # rows that wait for a parent's value show no computed value, so they
    # only fill up the five when too few rows compute now, which still
    # beats showing no example at all
    filled_rows += _pick_rows_column_by_column(
        example_rows_df.filter(~pl.col('solantis_idx').is_in(picked_ids)),
        filled_once_parents_filled,
        CHECK_EXAMPLE_ROW_COUNT - len(filled_rows),
    )
    # up to three rows where a formula disagrees with the known value first,
    # so a failed column shows its evidence, then agreeing rows up to five
    # in all, the same dicts
    disagreeing_rows = _pick_rows_column_by_column(
        example_rows_df, disagreeing_conditions, MAX_DISAGREEING_EXAMPLE_ROWS
    )
    agreeing_rows = _pick_rows_column_by_column(
        example_rows_df,
        agreeing_conditions,
        CHECK_EXAMPLE_ROW_COUNT - len(disagreeing_rows),
    )
    # each picked row becomes one {"target", "computed"} dict, the inputs
    # and target values next to what the formulas compute
    filled_examples = [
        _build_target_compute_example(row, formula_inputs, parent_steps)
        for row in filled_rows
    ]
    known_examples = [
        _build_target_compute_example(row, formula_inputs, parent_steps)
        for row in disagreeing_rows + agreeing_rows
    ]

    # --- Rows the step leaves empty ---
    # the computed rows with one column per target column that holds the
    # cause where the step leaves the cell empty, e.g.
    # "__cause_market_value" holds "formula input empty", null elsewhere
    rows_with_causes_lf = computed_lf.with_columns(
        cause_expr.alias(f'__cause_{column}')
        for column, cause_expr in cause_exprs.items()
    )
    still_missing_rows = _pick_still_missing_rows(
        rows_with_causes_lf=rows_with_causes_lf,
        target_columns=target_columns,
        example_target_columns=list(
            dict.fromkeys([*formula_input_columns, *target_columns])
        ),
        key_columns=[],
        example_builder_columns=computed_lf.collect_schema().names(),
        causes=COMPUTE_NOT_FILLED_CAUSES,
    )
    still_missing_examples = []
    for row in still_missing_rows:
        # the row's inputs and target values and what the formulas compute,
        # as the other examples show them
        example = _build_target_compute_example(
            picked_row=row,
            formula_inputs=formula_inputs,
            parent_steps=parent_steps,
        )
        # this row's causes, read from its __cause_<column> columns and
        # added to this row's example by target column name, e.g. {"target":
        # {"market_value": null}, ..., "cause": {"market_value": "formula
        # input empty"}}
        example['cause'] = _read_row_causes(
            row=row, target_columns=target_columns
        )
        still_missing_examples.append(example)
    return filled_examples, known_examples, still_missing_examples


@tool
def check_target_compute_step(
    step_id: str,
    depends_on: list[str],
    target_columns: list[str],
    formulas: dict[str, str],
    target_lf: Annotated[pl.LazyFrame, InjectedToolArg],
    plan_context: Annotated[Optional[dict], InjectedToolArg] = None,
) -> str:
    """Tests a target_compute step you are considering, on the full data.
    Use the result to decide whether the step goes into your plan, and to
    see which missing values remain after it. It reads the full target
    dataset.

    A target_compute step fills a missing cell with the value of a formula
    over other columns of the same row. For each target column the check
    runs its formula on every row and counts how many missing values it
    would fill. It names the cause for each one it leaves empty. A cause is
    an input column without a value, or a formula that gives none, such as
    a division by zero. It also tests the known values. A known value is a
    cell in a target column that already holds a value, and it agrees when
    the formula gives that value for its row, numbers at the column's usual
    decimals and text exactly.

    You must call it for every target_compute step, with the step's columns
    and formulas as you would write them in the plan. Only a step whose
    result is passed goes into your plan. A step passes only when it fills
    at least one missing value and its known values agree. When a formula
    needs a value that another step fills, check that step first and name
    it in this step's depends_on. The summary says what the check found,
    and the action says what to do next.

    Args:
        step_id: The step's id as you write it in the plan, e.g. "step_2".
        depends_on: The ids of the steps this step waits for, as you write
            them in the plan, e.g. ["step_1"], or [] when it waits for none.
        target_columns: The target columns the step fills, e.g.
            ["interest_due"], or several computed in the same step, e.g.
            ["interest_due", "balance_eur"].
        formulas: One SQL expression per column in target_columns, keyed
            by the column name, e.g. {"interest_due": "principal *
            annual_rate / 12"}. An expression reads only other columns of
            the target dataset, never the column it fills and never another
            column of this step. A formula reads one row at a time, so
            aggregates over rows such as AVG or SUM are not accepted.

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
        - columns: for each target column, what its formula would fill,
          what it leaves empty and why, its known values and its empty
          inputs, if any. known_compared is the number of known values
          whose row lets the formula compute a value, and known_agreeing
          how many of those the formula gives, e.g. {"column":
          "interest_due", "missing": 40, "filled": 31,
          "cells_not_filled_count": 9, "causes": {"formula input empty":
          9}, "known_compared": 210, "known_agreeing": 210, "formula":
          "principal * annual_rate / 12", "empty_inputs": {"annual_rate":
          9}}.
          If you list steps in depends_on, missing excludes the cells those
          parent steps fill. filled_using_parent_values holds the count of
          missing values this step can fill only after the parent steps
          have filled their values. When it is above 0, estimated is true,
          since the check counts these cells before the parent's values
          exist and this count holds only if the parent delivers them.
        - example_filled_rows: up to 5 rows the step would fill, taking
          the target columns in turn.
        - example_known_rows: up to 5 rows that hold a value the formula
          computes, those where it disagrees first, if any.
        - example_still_missing_rows: up to 5 rows the step leaves empty,
          with at least one row for each cause this check found, e.g.
          {"target": {"principal": 12000.0, "annual_rate": null,
          "interest_due": null}, "computed": {"interest_due": null},
          "cause": {"interest_due": "formula input empty"}}.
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
        Each example row shows the formulas' input columns and
        target_columns, and per target column the value its formula
        computes. In this row from example_filled_rows, the empty
        "interest_due" would get 50.0: {"target": {"principal": 12000.0,
        "annual_rate": 0.05, "interest_due": null}, "computed":
        {"interest_due": 50.0}}. A cell a parent step fills shows
        "<filled by step_1>" in target, and a value this step computes
        from it "<filled once step_1 fills annual_rate>" in computed.
        Returns one sentence naming the problem instead when a column does
        not exist, a formula is not valid, no column misses a value, or a
        formula cannot run on the data.
    """
    # --- Validate the arguments ---
    args_error = _validate_check_target_compute_step_args(
        target_lf, target_columns, formulas
    )
    if args_error:
        return args_error

    # --- Read what the parent steps fill ---
    # a sentence when a parent has no passing check, else per column the
    # ids of the rows the parents fill, e.g. {"unit_price": Series([1, 5])},
    # and the parent step_ids that fill it, e.g. {"unit_price": ["step_1"]},
    # and the columns whose parent fills are estimated
    parent_error, parent_fills, parent_steps, estimated_columns = (
        _read_parent_fills(plan_context, step_id, depends_on)
    )
    if parent_error:
        return parent_error
    # the columns the formulas read, e.g. ["unit_price", "quantity"]
    formula_input_columns = [
        name
        for formula in formulas.values()
        for name in pl.sql_expr(formula).meta.root_names()
    ]
    # the target with a boolean helper column __parent_filled_<column> per
    # target and formula input column, True in the rows where a parent step
    # fills that column and False otherwise
    parent_filled_lf = _mark_parent_fills(
        target_lf, parent_fills, [*target_columns, *formula_input_columns]
    )

    # --- Count, judge and pick examples ---
    # a formula that parses but cannot run on the data, e.g. one that
    # multiplies text, fails here, and the planner gets the engine's words
    try:
        column_results, is_filled_exprs, cause_exprs = (
            _count_target_compute_results(
                parent_filled_lf, target_columns, formulas
            )
        )
        filled_examples, known_examples, still_missing_examples = (
            _pick_target_compute_examples(
                target_lf=parent_filled_lf,
                target_columns=target_columns,
                formulas=formulas,
                parent_steps=parent_steps,
                cause_exprs=cause_exprs,
            )
        )
    except pl.exceptions.PolarsError as error:
        return (
            'A formula cannot run on the data. Polars says: '
            f'{str(error).strip()} Correct the formula and call this check '
            'again.'
        )
    # adds "estimated": True to the counts dict of each column whose count
    # rests on a parent's estimated fills, in the column or a formula input;
    # the planner agent gets the flag in `columns`, the record below too
    _mark_estimated_columns(
        column_results,
        estimated_columns,
        input_columns={
            column: pl.sql_expr(formulas[column]).meta.root_names()
            for column in target_columns
        },
    )
    result, action = _judge_step_check(
        column_results=column_results,
        strategy='target_compute',
        parent_steps=parent_steps,
    )

    # --- Build the reply and record the check ---
    check_output: dict[str, Any] = {'result': result}
    # the confidence the plan enrichment sets for the step, shown to the
    # planner only for a passed result, since a failed step cannot be planned
    if result == 'passed':
        check_output['estimated_confidence'] = compute_check_confidence(
            column_results, use_rare_match_rule=False
        )
    # one line per column with its formula and counts, the text the planner
    # reads to understand the result
    check_output['summary'] = _write_target_compute_summary(
        column_results, depends_on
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
        tool_name='check_target_compute_step',
        step_id=step_id,
        depends_on=depends_on,
        strategy='target_compute',
        args={'target_columns': target_columns, 'formulas': formulas},
        check_output=check_output,
        rows_lf=parent_filled_lf,
        # per target column, the condition the counts above used for the
        # cells this step fills, without the cells parent steps fill, so the
        # record holds exactly those
        is_filled_exprs=is_filled_exprs,
    )
    # the steps that passed so far, this one if it passed, and the values
    # they leave missing
    _add_passed_check_statuses_to_reply(check_output, plan_context, step_id)
    return json.dumps(check_output, default=str)
