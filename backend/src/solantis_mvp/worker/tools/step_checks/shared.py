"""Helpers every step check tool shares: confidence, records, parents,
judgment and examples."""

import math
import string
from typing import Any, Literal, Optional

import polars as pl

# share of a column's known values a step must reproduce for the column to
# pass, since below it the step's values differ from the target's
KNOWN_VALUES_AGREEMENT_SHARE = 0.95
# fewest known values compared for a column to count as verified, since
# fewer cannot tell agreement from chance and the column passes unverified
MIN_KNOWN_VALUES_COMPARED = 3
# confidence of a passing step that could not compare known values, and the
# least a verified one gets, because its keys match and each cell has one value
UNVERIFIED_STEP_CONFIDENCE = 0.6
# an unverified join that fills less than this share of a column's missing
# values may match keys by coincidence, so it gets the lowest confidence
RARE_MATCH_FILLED_SHARE = 0.1
RARE_MATCH_CONFIDENCE = 0.4
# z for 95 percent certainty, so a verified step's confidence is the agreement
# rate its comparisons prove with that certainty (Wilson score lower bound)
WILSON_Z = 1.96
# the most decimals a step's value is compared at with a known value
MAX_COMPARE_DECIMALS = 6
# rows shown in example_filled_rows and in example_known_rows, each
CHECK_EXAMPLE_ROW_COUNT = 5
# the most disagreeing rows among the known examples, so the rest always
# shows agreeing rows when there are any, also for a step that passes
MAX_DISAGREEING_EXAMPLE_ROWS = 3
# a column passes only when at least this share of its tested missing keys
# got a value, for a source with one request per key; finding fewer means
# paying a request per key for little fill, usually from the wrong source
PER_KEY_SOURCE_MIN_FOUND_SHARE = 0.5


def _build_match_check(
    known_lf: pl.LazyFrame, column: str, formula_expr: pl.Expr
) -> pl.Expr:
    """Build an expression that checks, for each row, that a formula
    gives the column's actual value.

    Numbers match when they agree at the most common number of decimals
    of the column's known values, e.g. 6.333 matches 6.33 when most
    values have 2 decimals. Anything else must be exactly equal.

    Args:
        known_lf: The rows whose column value and formula inputs are
            known.
        column: The column the formula computes, e.g. "market_value".
        formula_expr: The formula, e.g. pl.sql_expr("price * quantity").

    Returns:
        An expression giving one True or False per row: True where the
        formula's value matches the column's value, False where it does
        not or either is null.
    """
    actual_expr = pl.col(column)
    column_dtype = known_lf.collect_schema()[column]
    # the type of the formula's result, e.g. Float64 for price * quantity,
    # read from the query plan without computing any value
    formula_dtype = known_lf.select(formula_expr).collect_schema().dtypes()[0]

    if not (column_dtype.is_numeric() and formula_dtype.is_numeric()):
        # not numbers, e.g. text: compare both as text, so "Ann Lee"
        # matches only "Ann Lee". A comparison with null gives null,
        # which fill_null turns into False, a mismatch
        return (
            formula_expr.cast(pl.String) == actual_expr.cast(pl.String)
        ).fill_null(False)

    # count the decimals each known value is written with: write the
    # number as text ("1234.56"), split it at the decimal point
    # (["1234", "56"]), take the part after it ("56", or null for a
    # number without one, e.g. "12") and count its characters (2). A
    # null count means no decimals, so it becomes 0
    decimals_expr = (
        actual_expr.cast(pl.String)
        .str.split('.')
        .list.get(1, null_on_oob=True)
        .str.len_chars()
        .fill_null(0)
    )
    # the most common decimal count over all known values, e.g. 2 when
    # most are amounts like 1234.56. mode() returns every most common
    # count on a tie, first() keeps one, and item() reads the single
    # value; an empty known_lf gives None, read as 0
    common_decimals = (
        known_lf.select(decimals_expr.mode().first()).collect().item() or 0
    )
    # a value matches when it is at most half a unit of the last decimal
    # away, i.e. when it rounds to the actual value: 0.005 for 2
    # decimals, so 6.333 matches 6.33 but 6.0 does not match 6.01. The
    # tiny margin absorbs float error, e.g. 6.335 stored as 6.33499999
    tolerance = 0.5 * 10 ** -min(common_decimals, MAX_COMPARE_DECIMALS)
    # a null on either side gives null, which fill_null turns into False
    is_close = (formula_expr - actual_expr).abs() <= tolerance + 1e-9
    return is_close.fill_null(False)


def compute_check_confidence(
    column_results: list[dict], use_rare_match_rule: bool
) -> float:
    """Compute the expected confidence of a step whose check passed.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them, e.g. [{"column": "industry",
            "missing": 521, "filled": 472, ..., "known_compared": 4341,
            "known_agreeing": 4341}].
        use_rare_match_rule: True for a join, whose keys can match by
            coincidence across two files, False for a lookup within the
            target, where a shared key always means the same thing.

    Returns:
        The confidence of the column with the weakest evidence, rounded
        down to 2 decimals, e.g. 0.77 when one column has 13 of 13 known
        values agreeing.
    """
    confidences = []
    for column_result in column_results:
        known_compared_count = column_result['known_compared']
        known_agreeing_count = column_result['known_agreeing']
        # with too few known values to compare, as in enrichment, how many
        # missing values a join fills is the strongest signal. Under 10
        # percent the matches may be coincidence, and above it likely right
        if known_compared_count < MIN_KNOWN_VALUES_COMPARED:
            filled_share = (
                column_result['filled'] / column_result['missing']
                if column_result['missing']
                else 0
            )
            confidences.append(
                RARE_MATCH_CONFIDENCE
                if use_rare_match_rule
                and filled_share < RARE_MATCH_FILLED_SHARE
                else UNVERIFIED_STEP_CONFIDENCE
            )
            continue
        # with enough known values, the confidence is the lowest agreement
        # rate the comparisons prove with 95 percent certainty (Wilson score
        # lower bound), so 13 of 13 proves 0.77 and 4,341 of 4,341 0.99
        agreement_share = known_agreeing_count / known_compared_count
        z_squared = WILSON_Z**2
        agreement_lower_bound = (
            agreement_share
            + z_squared / (2 * known_compared_count)
            - WILSON_Z
            * math.sqrt(
                agreement_share * (1 - agreement_share) / known_compared_count
                + z_squared / (4 * known_compared_count**2)
            )
        ) / (1 + z_squared / known_compared_count)
        # a verified step never ranks below an unverified one
        confidences.append(
            max(UNVERIFIED_STEP_CONFIDENCE, agreement_lower_bound)
        )
    # the step is as trustworthy as its weakest column, and rounding down
    # keeps the confidence from claiming more than the evidence shows
    return math.floor(min(confidences) * 100 + 1e-9) / 100


def _join_step_ids(step_ids: list[str]) -> str:
    """Name step ids joined with commas and a last "and".

    Args:
        step_ids: The step ids, e.g. ["step_1", "step_2", "step_4"].

    Returns:
        The ids, e.g. "step_1, step_2 and step_4", or "step_1" for one.
    """
    return ' and '.join(
        [', '.join(step_ids[:-1]), step_ids[-1]]
        if len(step_ids) > 1
        else step_ids
    )


def _write_fill_count_text(
    column_result: dict[str, Any], depends_on: list[str]
) -> str:
    """Write the part of a summary line that says how many of a column's
    missing values the step would fill, an upper bound when some depend on
    parent steps.

    Args:
        column_result: The column's counts, with missing, filled and
            filled_using_parent_values when some filled cells depend on a
            parent's fill.
        depends_on: The step's parents, e.g. ["step_1", "step_2"], or []
            without parents.

    Returns:
        The text, e.g. "5 of 8 missing values would be filled", or "up to 5
        of 5 missing values would be filled; 5 depend on values that step_1
        and step_2 fill", or "no missing value left to fill" when parents
        fill every missing value or the column has none.
    """
    if column_result['missing'] == 0:
        return 'no missing value left to fill'
    count_text = (
        f'{column_result["filled"]:,} of {column_result["missing"]:,} '
        'missing values would be filled'
    )
    using_parent_values_count = column_result.get(
        'filled_using_parent_values', 0
    )
    if not using_parent_values_count:
        return count_text
    depend_verb = 'depends' if using_parent_values_count == 1 else 'depend'
    fill_verb = 'fills' if len(depends_on) == 1 else 'fill'
    return (
        f'up to {count_text}; {using_parent_values_count:,} {depend_verb} '
        f'on values that {_join_step_ids(depends_on)} {fill_verb}'
    )


def _write_known_values_text(
    column_result: dict[str, Any], step_name: str
) -> str:
    """Write the sentence of a summary line describing one step column's
    known values.

    Args:
        column_result: The column's counts, with known_compared and
            known_agreeing.
        step_name: What the step is called in the sentence, e.g. "join",
            "lookup" or "formula".

    Returns:
        The sentence, e.g. "Known values: 7 of 7 agree.", or with no known
        value compared "Known values: none could be compared, so this join
        is not verified on any known value.", or with one or two that all
        agree "Known values: 2 of 2 agree, too few to verify the join,
        since fewer than 3 agreeing values can be chance."
    """
    compared_count = column_result['known_compared']
    agreeing_count = column_result['known_agreeing']
    if compared_count == 0:
        return (
            'Known values: none could be compared, so this '
            f'{step_name} is not verified on any known value.'
        )
    # a column whose few known values all agree is named unverified, with
    # why; a disagreeing one fails, and the action says so instead
    if (
        compared_count < MIN_KNOWN_VALUES_COMPARED
        and agreeing_count == compared_count
    ):
        return (
            f'Known values: {agreeing_count:,} of {compared_count:,} agree, '
            f'too few to verify the {step_name}, since fewer than '
            f'{MIN_KNOWN_VALUES_COMPARED} agreeing values can be chance.'
        )
    return f'Known values: {agreeing_count:,} of {compared_count:,} agree.'


def _sends_one_request(request_template: str) -> bool:
    """Tell whether a web lookup step sends one request for all its keys.

    Args:
        request_template: The search query or URL with key column names in
            braces, e.g. "https://airports.example.com/{iata_code}".

    Returns:
        True when the template has no key column in braces, e.g. for
        "https://airports.example.com/europe", which every key shares.
    """
    return all(
        placeholder is None
        for _, placeholder, _, _ in string.Formatter().parse(request_template)
    )


def _join_column_names(columns: list[str], conjunction: str) -> str:
    """Name columns in backticks, joined with commas and a last word.

    Args:
        columns: The column names, e.g. ["unit_price", "quantity"].
        conjunction: The word before the last name, e.g. "or".

    Returns:
        The names, e.g. "`unit_price` or `quantity`", or
        "`account_id`, `instrument_id` and `snapshot_date`" for three names
        joined with "and".
    """
    quoted_names = [f'`{column}`' for column in columns]
    return f' {conjunction} '.join(
        [', '.join(quoted_names[:-1]), quoted_names[-1]]
        if len(quoted_names) > 1
        else quoted_names
    )


def _record_check_result(
    plan_context: Optional[dict],
    tool_name: str,
    step_id: str,
    depends_on: list[str],
    strategy: Literal[
        'source_join', 'target_lookup', 'web_lookup', 'target_compute'
    ],
    args: dict[str, Any],
    check_output: dict[str, Any],
    rows_lf: pl.LazyFrame,
    is_filled_exprs: dict[str, pl.Expr],
    web_requests: Optional[int] = None,
) -> None:
    """Record a check call in the plan context, for the plan validators
    and for checks of steps that depend on this one.

    Args:
        plan_context: The planner's context dict, or None outside the
            planner, when nothing is recorded.
        tool_name: The check tool's name, e.g. "check_source_join_step".
        step_id: The step id the planner gave the check, e.g. "step_2".
        depends_on: The step ids the planner gave as the step's parents,
            e.g. ["step_1"].
        strategy: The strategy of the step the tool checks, e.g.
            "source_join", shown in the passing checks of later replies.
        args: The planner's arguments of the call, e.g. {"target_columns":
            ["city"], "key_columns": ["office_id"]}.
        check_output: The reply dict, read for its result and columns.
        rows_lf: The target rows with solantis_idx and the columns the check
            added for its counts, e.g. "__fill_city" for a join.
        is_filled_exprs: Per target column the expression that is True in a
            row the step fills, e.g. {"city": pl.col("city").is_null() &
            pl.col("__fill_city").is_not_null()}.
        web_requests: The web requests a web lookup step sends; None for
            the other strategies, which send none.

    Returns:
        None. Appends to plan_context["tool_call_results"][tool_name] one
        dict with call_number, step_id, depends_on, parent_call_numbers,
        strategy, args, result, estimated_confidence, columns,
        filled_row_ids, the ids per column as a UInt32 Series, and
        web_requests.
    """
    if plan_context is None:
        return
    # the ids of the rows the step would fill, per column, e.g. {"city":
    # Series([3, 8, 11])}
    filled_row_ids = {
        column: (
            rows_lf.filter(is_filled)
            .select('solantis_idx')
            .collect()
            .to_series()
            .cast(pl.UInt32)
        )
        for column, is_filled in is_filled_exprs.items()
    }
    # the order of the call among all check calls of every tool, so the
    # newest check of a step is found across the tools' lists
    call_number = 1 + sum(
        len(records)
        for records in plan_context['tool_call_results'].values()
        if isinstance(records, list)
    )
    # the call_number of each parent's current check, the one this check
    # counted the parent's fills from; the check goes stale once a parent
    # passes a newer check
    current_passed_checks, _ = _find_current_checks(plan_context)
    # per parent step id the call_number of its current check, e.g.
    # {"step_1": 1, "step_2": 2}
    parent_call_numbers = {
        parent_id: current_passed_checks[parent_id]['call_number']
        for parent_id in depends_on
        if parent_id in current_passed_checks
    }
    # one record per check call. The plan validators match a planned step
    # to it by step_id, and checks of later steps read filled_row_ids
    plan_context['tool_call_results'].setdefault(tool_name, []).append(
        {
            'call_number': call_number,
            'step_id': step_id,
            'depends_on': depends_on,
            'parent_call_numbers': parent_call_numbers,
            'strategy': strategy,
            # the args as the planner agent passed them to the check tool
            'args': args,
            'result': check_output['result'],
            # the reply's confidence, None for a failed check, which has none
            'estimated_confidence': check_output.get('estimated_confidence'),
            'columns': check_output['columns'],
            'filled_row_ids': filled_row_ids,
            'web_requests': web_requests,
        }
    )


def _find_current_checks(
    plan_context: dict,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Find the current check of every step id, across all check tools.

    A step's current check is its newest check that passed. A failed check
    is a variant of the step that did not work, so it changes nothing, and
    a pass that repeats the current one, with the same args, parents and
    parent checks, changes nothing either. A passing check goes stale when
    a parent step passes a newer check afterwards, since it counted the
    parent's old fills; a stale check is not current, nor are the checks
    of the steps that build on it.

    Args:
        plan_context: The planner's context dict, with the records of every
            check tool in plan_context["tool_call_results"].

    Returns:
        Two values:
        - current_passed_checks: per step id its current record, in the
          order the steps first passed, e.g. {"step_1": {...}, "step_2":
          {...}}. Built anew on every call; the records in plan_context
          are never changed.
        - stale_step_ids: the steps whose newest passing check is stale,
          e.g. {"step_3", "step_5"} after step_2 passed again.
    """
    # every passing record of every tool, oldest call first
    passed_records = sorted(
        (
            record
            for records in plan_context['tool_call_results'].values()
            if isinstance(records, list)
            for record in records
            if record['result'] == 'passed'
        ),
        key=lambda record: record['call_number'],
    )
    # per step id its newest passing record, e.g. {"step_1": <call 1>,
    # "step_2": <call 6>} when step_2 passed at calls 2 and 6 with a change.
    # A later pass of a step replaces the earlier one, and the step keeps
    # its place
    current_passed_checks: dict[str, dict[str, Any]] = {}
    for record in passed_records:
        earlier_record = current_passed_checks.get(record['step_id'])
        # a pass with the same args, parents and parent checks repeats the
        # earlier one, so the earlier record stays and the steps depending
        # on it do not go stale
        is_repeat = earlier_record is not None and all(
            record[field] == earlier_record[field]
            for field in ('args', 'depends_on', 'parent_call_numbers')
        )
        if not is_repeat:
            current_passed_checks[record['step_id']] = record

    # --- Drop the stale checks ---
    # in call order, so a parent is judged before the children that used
    # it, and a child of a dropped parent is dropped too
    stale_step_ids: set[str] = set()
    for record in sorted(
        current_passed_checks.values(), key=lambda record: record['call_number']
    ):
        # stale when a parent has no current check any more, or a newer one
        # than the check this record used, e.g. step_3 used step_2's call 2
        # and step_2's current check is call 6
        is_stale = any(
            current_passed_checks.get(parent_id, {}).get('call_number')
            != used_call_number
            for parent_id, used_call_number in record[
                'parent_call_numbers'
            ].items()
        )
        if is_stale:
            del current_passed_checks[record['step_id']]
            stale_step_ids.add(record['step_id'])
    return current_passed_checks, stale_step_ids


def _read_parent_fills(
    plan_context: Optional[dict], step_id: str, depends_on: list[str]
) -> tuple[Optional[str], dict[str, pl.Series], dict[str, list[str]], set[str]]:
    """Read which cells a checked step's parents fill, from their current
    checks, as `_find_current_checks` finds them.

    Args:
        plan_context: The planner's context dict, or None outside the
            planner, when no parent can be read.
        step_id: The id of the step being checked, e.g. "step_3".
        depends_on: The ids of its parents, e.g. ["step_1", "step_2"].

    Returns:
        Four values:
        - error: None when every parent can be used, else the sentence the
          tool returns to the planner instead of checking, e.g. "step_1
          has no passing check. ..." for a parent that never passed, or
          "step_3 needs a new check before this step can use it. ..." for
          a parent whose check is stale.
        - parent_fills: per column the ids of the rows the parents fill,
          e.g. {"unit_price": Series([1, 5]), "quantity": Series([6, 7,
          8])}; {} with an error or when no parent fills a cell.
        - parent_steps: per column the parent step_ids that fill it, e.g.
          {"unit_price": ["step_1"]}; {} with an error or when no parent
          fills a cell.
        - estimated_columns: the set of columns in which a parent's fills
          are estimated, e.g. {"context_window_tokens"}. That is when the
          parent is a web lookup that tested a sample of keys, or its fills
          wait for a value its own parent fills or estimates. Empty with an
          error or when every parent's fills are exact.
    """
    if plan_context is None or not depends_on:
        return None, {}, {}, set()
    if step_id in depends_on:
        return (
            f'{step_id} cannot wait for itself. Leave it out of depends_on.',
            {},
            {},
            set(),
        )
    # per parent id its current check, e.g. {"step_1": {...}}; a parent that
    # never passed, or whose check is stale, is left out
    current_passed_checks, stale_step_ids = _find_current_checks(plan_context)
    newest_records = {
        parent_id: current_passed_checks[parent_id]
        for parent_id in depends_on
        if parent_id in current_passed_checks
    }
    # a parent is stale when its own parent passed a newer check after it
    # was checked, e.g. step_5 depends on step_3, which depends on step_2,
    # and step_2 passed again after step_3 was checked; step_3 must be
    # checked again before step_5 can use its fills
    stale_parents = [
        parent_id for parent_id in depends_on if parent_id in stale_step_ids
    ]
    if stale_parents:
        # e.g. "step_3" or "step_3 and step_5"
        stale_parents_text = _join_step_ids(stale_parents)
        need_verb = 'needs' if len(stale_parents) == 1 else 'need'
        return (
            f'{stale_parents_text} {need_verb} a new check before this step '
            f'can use {"it" if len(stale_parents) == 1 else "them"}. Check '
            f'{stale_parents_text} again first, then check this step again.',
            {},
            {},
            set(),
        )
    parent_steps_without_pass = [
        parent_id for parent_id in depends_on if parent_id not in newest_records
    ]
    if parent_steps_without_pass:
        # e.g. "step_1 and step_2"
        parent_steps_text = _join_step_ids(parent_steps_without_pass)
        verb = 'has' if len(parent_steps_without_pass) == 1 else 'have'
        return (
            f'{parent_steps_text} {verb} no passing check. Check '
            f'{parent_steps_text} first, then check this step again. If '
            f'{parent_steps_text} cannot pass, change this step so it no '
            f'longer needs {parent_steps_text}, and check it again.',
            {},
            {},
            set(),
        )
    # every parent passed its own check, so their fills count. Per column
    # the row id lists of every parent that fills it, and those parents
    row_id_lists: dict[str, list[pl.Series]] = {}
    parent_steps: dict[str, list[str]] = {}
    estimated_columns: set[str] = set()
    for parent_id in depends_on:
        parent_record = newest_records[parent_id]
        # the parent's columns whose counts are estimated, e.g. a sampled
        # web lookup, so the cells it fills there are estimated too
        parent_estimated_columns = {
            column_result['column']
            for column_result in parent_record['columns']
            if column_result.get('estimated')
        }
        for column, row_ids in parent_record['filled_row_ids'].items():
            row_id_lists.setdefault(column, []).append(row_ids)
            if len(row_ids):
                parent_steps.setdefault(column, []).append(parent_id)
                if column in parent_estimated_columns:
                    estimated_columns.add(column)
    # per column its parents' id lists joined into one Series, ids in more
    # than one list kept once and in order, e.g. [3, 4] and [4, 9] into
    # [3, 4, 9]. parent_fills and parent_steps are both {} when no parent
    # fills any cell
    parent_fills = {
        column: pl.concat(lists).unique().sort()
        for column, lists in row_id_lists.items()
    }
    return None, parent_fills, parent_steps, estimated_columns


def _mark_parent_fills(
    target_lf: pl.LazyFrame,
    parent_fills: dict[str, pl.Series],
    columns: list[str],
) -> pl.LazyFrame:
    """Add to the target one flag per column that is True in the rows a
    parent step fills.

    Args:
        target_lf: The target dataset, with solantis_idx.
        parent_fills: Per column the ids of the rows the parents fill, from
            `_read_parent_fills`, e.g. {"unit_price": Series([1, 5])}.
        columns: The columns the check reads or fills, each getting a flag,
            e.g. ["market_value", "unit_price", "quantity"].

    Returns:
        The target with a "__parent_filled_<column>" column per column,
        False everywhere for a column no parent fills, e.g.
        "__parent_filled_unit_price" True in rows 1 and 5.
    """
    # implode turns the ids into one list value, so is_in checks each row's
    # id against the whole list, e.g. Series([1, 5]) into Series([[1, 5]])
    return target_lf.with_columns(
        (
            pl.col('solantis_idx').is_in(parent_fills[column].implode())
            if column in parent_fills
            else pl.lit(False)
        ).alias(f'__parent_filled_{column}')
        for column in dict.fromkeys(columns)
    )


def _mark_estimated_columns(
    column_results: list[dict[str, Any]],
    estimated_columns: set[str],
    input_columns: dict[str, list[str]],
) -> None:
    """Mark a target column's counts as estimated when they depend on
    a parent step's estimated fills.

    That is the case when a parent fills some of the column's cells with
    an estimated count, or fills one of the column's input columns, a key
    or formula input, with an estimated count.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them.
        estimated_columns: The columns in which a parent's fills are
            estimated, from `_read_parent_fills`, e.g.
            {"context_window_tokens"}.
        input_columns: Per target column the columns the step uses to fill
            it, its keys or formula inputs, e.g. {"market_value":
            ["unit_price", "quantity"]}.

    Returns:
        None. Adds "estimated": True to the counts dict of each marked
        column, e.g. {"column": "market_value", "missing": 5, ...,
        "estimated": True}. The tool then returns these dicts to the planner
        agent in the JSON field `columns`, and `_record_check_result` stores
        them in plan_context["tool_call_results"], where the checks of child
        steps read the flag from.
    """
    for column_result in column_results:
        column = column_result['column']
        # the step leaves out the cells a parent is estimated to fill, or
        # fills cells from values a parent is estimated to fill
        if column in estimated_columns or any(
            input_column in estimated_columns
            for input_column in input_columns.get(column, [])
        ):
            column_result['estimated'] = True


def _add_passed_check_statuses_to_reply(
    check_output: dict[str, Any], plan_context: Optional[dict], step_id: str
) -> None:
    """Add to the current check's reply every step that passed its check
    so far, earlier steps and the current one if it passed, and the values
    those steps leave missing, so the planner agent sees where it stands
    without checking a step again. A passing check that makes the checks
    of steps depending on it stale also asks for those steps to be checked
    again.

    Reads the records in plan_context and changes nothing there.

    Args:
        check_output: The reply dict of the check tool that calls this
            function. The tool records its own call first, so its step is
            among the passing checks when it passed.
        plan_context: The planner's context dict, or None outside the
            planner, when nothing is added.
        step_id: The id of the step the calling tool checked, e.g.
            "step_2".

    Returns:
        None. Adds to check_output "passing_checks_so_far", one dict per
        step whose current check passed, in the order the steps first
        passed, e.g. {"step_id": "step_1", "strategy": "target_lookup",
        "depends_on": [], "target_columns": ["unit_price"], "key_columns":
        ["instrument_id"], "filled": 2, "missing": 2,
        "estimated_confidence": 0.67}, and "still_missing", per column the
        values left after those steps, only columns with any, e.g.
        {"cost_basis": 3}, or {} when nothing is left. For a passing check
        with stale steps depending on it, the action ends with e.g.
        "step_3 and step_5 depend on this step and were checked before this
        change. Check them again."
    """
    if plan_context is None:
        return
    # the current check of every step that has one, so without the steps
    # that never passed and those whose check went stale. A list of check
    # records as `_record_check_result` writes them, in the order the steps
    # first passed, e.g. [{"call_number": 1, "step_id": "step_1", ...,
    # "filled_row_ids": {...}}, {"call_number": 2, "step_id": "step_2", ...}]
    current_passed_checks, stale_step_ids = _find_current_checks(plan_context)
    passing_records = list(current_passed_checks.values())

    # --- Steps to check again ---
    # the stale steps that depend on this step, directly or through other
    # stale steps, e.g. step_3 depends on step_2 and step_5 on step_3
    if check_output['result'] == 'passed' and stale_step_ids:
        # the passing records of the stale steps, oldest call first, so a
        # parent always comes before the steps depending on it
        stale_records = sorted(
            (
                record
                for records in plan_context['tool_call_results'].values()
                if isinstance(records, list)
                for record in records
                if record['step_id'] in stale_step_ids
                and record['result'] == 'passed'
            ),
            key=lambda record: record['call_number'],
        )
        # per stale step id its parents in its newest passing record, the
        # one that went stale; the key is the record's step_id and the value
        # its depends_on, e.g. {"step_3": ["step_1", "step_2"], "step_5":
        # ["step_3"]}. A newer record of a step overwrites an older one
        stale_depends_on: dict[str, list[str]] = {}
        for record in stale_records:
            stale_depends_on[record['step_id']] = record['depends_on']
        # this step and every stale step depending on it, collected in call
        # order, e.g. {"step_2"}, then step_3 joins since it depends on
        # step_2, then step_5 since it depends on step_3
        dependent_step_ids = {step_id}
        for stale_id, parent_ids in stale_depends_on.items():
            if dependent_step_ids & set(parent_ids):
                dependent_step_ids.add(stale_id)
        steps_to_check_again = sorted(dependent_step_ids - {step_id})
        if steps_to_check_again:
            is_one_step = len(steps_to_check_again) == 1
            check_output['action'] += (
                f' {_join_step_ids(steps_to_check_again)} '
                f'{"depends" if is_one_step else "depend"} on this step and '
                f'{"was" if is_one_step else "were"} checked before this '
                f'change. Check {"it" if is_one_step else "them"} again.'
            )

    # --- Passing checks so far ---
    # per step its id, strategy and parents, the args as the planner agent
    # passed them, and its counts over all its columns
    passing_checks = []
    for record in passing_records:
        passing_check = {
            'step_id': record['step_id'],
            'strategy': record['strategy'],
            'depends_on': record['depends_on'],
            **record['args'],
            'filled': sum(result['filled'] for result in record['columns']),
            'missing': sum(result['missing'] for result in record['columns']),
        }
        if any(result.get('estimated') for result in record['columns']):
            passing_check['estimated'] = True
        passing_check['estimated_confidence'] = record['estimated_confidence']
        passing_checks.append(passing_check)
    check_output['passing_checks_so_far'] = passing_checks

    # --- Values still missing ---
    # per column the distinct rows all passing steps fill, so two steps on
    # one column never count a cell twice
    rows_filled_per_column: dict[str, set[int]] = {}
    for record in passing_records:
        for column, row_ids in record['filled_row_ids'].items():
            rows_filled_per_column.setdefault(column, set()).update(
                row_ids.to_list()
            )
    # each column's missing count in the dataset minus those rows, only the
    # columns with values left, e.g. {"cost_basis": 3}
    still_missing = {}
    for column, missing_count in plan_context.get('missing_counts', {}).items():
        left_count = missing_count - len(
            rows_filled_per_column.get(column, set())
        )
        if left_count > 0:
            still_missing[column] = left_count
    check_output['still_missing'] = still_missing


def _write_web_keys_left_text(column_results: list[dict]) -> str:
    """Write how many distinct key values a web step still misses.

    Each column's keys left are its keys to look up minus the keys the step
    fills, where a sampled column scales its found share to the untested
    keys the way its counts do. The columns' keys left are summed, an upper
    bound since columns often share key values.

    Args:
        column_results: One dict per target column with the web counts
            missing_values_to_look_up, missing_values_tested and
            missing_values_found.

    Returns:
        A sentence such as "At most 8 distinct key values are still
        missing." or "At most 1 distinct key value is still missing."
    """
    keys_left_count = 0
    for column_result in column_results:
        to_look_up = column_result.get('missing_values_to_look_up', 0)
        tested = column_result.get('missing_values_tested', 0)
        found = column_result.get('missing_values_found', 0)
        untested_found = (
            round(found / tested * (to_look_up - tested)) if tested else 0
        )
        keys_left_count += to_look_up - found - untested_found
    keys_text = (
        '1 distinct key value is'
        if keys_left_count == 1
        else f'{keys_left_count:,} distinct key values are'
    )
    return f'At most {keys_text} still missing.'


def _judge_step_check(
    column_results: list[dict],
    strategy: Literal[
        'source_join', 'target_lookup', 'web_lookup', 'target_compute'
    ],
    source_handle: Optional[str] = None,
    key_columns: Optional[list[str]] = None,
    request_template: Optional[str] = None,
    notes: str = '',
    parent_steps: Optional[dict[str, list[str]]] = None,
) -> tuple[str, str]:
    """Decide whether a checked step can be planned as called and write
    what the planner does next.

    Args:
        column_results: The counts per target column, as the check's
            counting function returns them.
        strategy: The step's strategy, e.g. "source_join".
        source_handle: The source a source_join step reads, e.g.
            "supplier_catalog", or None for a lookup.
        key_columns: The key columns of a target_lookup step, e.g.
            ["instrument_id", "snapshot_date"], or None for a join.
        request_template: The search query or URL of a web_lookup step,
            e.g. "{iata_code} airport elevation", or None for the others.
        notes: What a passed step could improve, from
            `_write_web_lookup_notes`, or "" when nothing applies.
        parent_steps: Per column the parent step_ids that fill it, from
            `_read_parent_fills`, e.g. {"quantity": ["step_1"]}, named when
            they leave a column nothing to fill; None or {} without parents.

    Returns:
        The result and the action, e.g. ("passed", "This step can go into
        your plan unchanged. 148 values are still missing after this step
        ...") or ("failed", "This join does not give the values of
        `unit_price_usd`, ...").

    Raises:
        ValueError: For a strategy without a check tool.
    """
    # the parts that go into the action's sentences, e.g. "{step_name} fills
    # none of its 4 missing values", "only 1 of 11 known values agree with
    # {source_reference}", "look for another way: {other_ways}"
    if strategy == 'source_join':
        step_name = 'this join'
        source_reference = f'`{source_handle}`'
        other_ways = (
            'another key, another source column, another source file, the '
            'target itself or the web'
        )
    elif strategy == 'target_lookup':
        step_name = 'this lookup'
        keys_text = _join_column_names(key_columns or [], conjunction='and')
        source_reference = f'other rows sharing the same {keys_text}'
        other_ways = 'another key, a source file or the web'
    elif strategy == 'web_lookup':
        step_name = 'this web lookup'
        source_reference = f'the results of `{request_template}`'
        other_ways = 'another web source or another search, or another strategy'
    elif strategy == 'target_compute':
        step_name = 'this computation'
        # each column is compared with its own formula, set in the loop
        source_reference = ''
        other_ways = 'a source file, a lookup in the target or the web'
    else:
        raise ValueError(f'no check tool for strategy {strategy!r}')

    # --- Columns the step cannot fill unchanged ---
    # each failed column with the reason, e.g. {"restocked_on":
    # "`restocked_on`: only 0 of 10 known values agree with
    # `supplier_catalog`."}
    failure_reasons = {}
    columns_with_disagreeing_known_values = set()
    # per column without a missing value for this step, its reason without
    # the period, e.g. "step_1 already fills every missing value in
    # `quantity`"; it fails, but needs no other way to be filled
    nothing_left_reasons = {}
    for column_result in column_results:
        column = column_result['column']
        known_compared_count = column_result['known_compared']
        known_agreeing_count = column_result['known_agreeing']
        if column_result['missing'] == 0:
            # the parents that fill this column, or [] when it had no
            # missing value in the data to begin with
            column_parents = (parent_steps or {}).get(column, [])
            nothing_left_reasons[column] = (
                f'{_join_step_ids(column_parents)} already '
                f'{"fills" if len(column_parents) == 1 else "fill"} every '
                f'missing value in `{column}`'
                if column_parents
                else f'`{column}` has no missing value'
            )
            failure_reasons[column] = f'{nothing_left_reasons[column]}.'
            continue
        # with enough known values, under 95 percent agreeing means the
        # step's values differ from the target's
        if known_compared_count >= MIN_KNOWN_VALUES_COMPARED:
            values_disagree = (
                known_agreeing_count / known_compared_count
                < KNOWN_VALUES_AGREEMENT_SHARE
            )
        # with only one or two known values, one that disagrees fails the
        # column, since it is the only evidence there is and it says the
        # step's values differ
        else:
            values_disagree = known_agreeing_count < known_compared_count
        # a web lookup column fails when too few tested missing keys got a
        # value. A page all keys share needs only one found, since it is one
        # request, and a request per key needs half its tested missing keys
        missing_tested_count = column_result.get('missing_values_tested', 0)
        missing_found_count = column_result.get('missing_values_found', 0)
        if strategy == 'web_lookup' and missing_tested_count:
            sends_one_request = _sends_one_request(request_template or '')
            min_found_count = (
                1
                if sends_one_request
                # half of the tested missing keys, e.g. 4 of 8
                else math.ceil(
                    missing_tested_count * PER_KEY_SOURCE_MIN_FOUND_SHARE
                )
            )
            # which keys were tested, so the planner sees a small count is a
            # sample on purpose, e.g. "this check tested a random sample of 8
            # of the 120 keys with a missing `x`"
            missing_to_look_up_count = column_result[
                'missing_values_to_look_up'
            ]
            if missing_tested_count < missing_to_look_up_count:
                tested_text = (
                    f'this check tested a random sample of '
                    f'{missing_tested_count} of the '
                    f'{missing_to_look_up_count:,} keys with a missing '
                    f'`{column}`'
                )
            else:
                tested_text = (
                    f'this check tested all {missing_tested_count} keys with '
                    f'a missing `{column}`'
                )
            # the reason gives the count needed, so the planner knows how
            # far the step fell short
            if missing_found_count < min_found_count and sends_one_request:
                failure_reasons[column] = (
                    f'`{column}`: {tested_text}, and {step_name} found the '
                    'value for none of them.'
                )
                continue
            if missing_found_count < min_found_count:
                failure_reasons[column] = (
                    f'`{column}`: {tested_text}, and {step_name} found the '
                    f'value for only {missing_found_count}. A step with one '
                    f'request per key needs at least {min_found_count} of '
                    f'the {missing_tested_count}.'
                )
                continue
        # a target compute column also says why it fills none, its inputs
        # are empty, its formula gives no value, or both, e.g. ", because
        # the input columns `unit_price` or `quantity` are empty in all of
        # them"
        causes_text = ''
        if strategy == 'target_compute':
            formula_text = f'`{column_result["formula"]}`'
            source_reference = f'the output of {formula_text}'
            causes = column_result.get('causes', {})
            input_empty_count = causes.get('formula input empty', 0)
            no_value_count = causes.get('formula gives no value', 0)
            empty_inputs = list(column_result.get('empty_inputs', {}))
            input_columns_text = (
                f'the input column{"" if len(empty_inputs) == 1 else "s"} '
                f'{_join_column_names(empty_inputs, conjunction="or")} '
                f'{"is" if len(empty_inputs) == 1 else "are"} empty'
            )
            no_value_text = f'{formula_text} gives no value for'
            if input_empty_count and no_value_count:
                causes_text = (
                    f', because {input_columns_text} in '
                    f'{input_empty_count:,} of them, and {no_value_text} the '
                    f'other {no_value_count:,}'
                )
            elif input_empty_count:
                causes_text = f', because {input_columns_text} in all of them'
            elif no_value_count:
                causes_text = (
                    f', because {no_value_text} them, although their inputs '
                    'have values'
                )
        # "only 0 of 5 agree" reads oddly, so none agreeing gets its own
        # wording, e.g. "no known value agrees with `catalog` (0 of 5)"
        disagreement_text = (
            f'no known value agrees with {source_reference} '
            f'(0 of {known_compared_count:,})'
            if known_agreeing_count == 0
            else f'only {known_agreeing_count:,} of {known_compared_count:,} '
            f'known values agree with {source_reference}'
        )
        if values_disagree:
            columns_with_disagreeing_known_values.add(column)
        # a step that gives none of a column's missing values a value
        # cannot fill the column. A target compute column adds its
        # disagreeing known values, so a wrong formula is not hidden behind
        # empty inputs
        if column_result['filled'] == 0:
            failure_reasons[column] = (
                f'`{column}`: {step_name} fills none of its '
                f'{column_result["missing"]:,} missing values{causes_text}'
                + (
                    f', and {disagreement_text}.'
                    if strategy == 'target_compute' and values_disagree
                    else '.'
                )
            )
        # known values that disagree mean the values the step fills would
        # be wrong too
        elif values_disagree:
            failure_reasons[column] = f'`{column}`: {disagreement_text}.'

    # --- Passed ---
    # the step goes into the plan unchanged, and the values it leaves
    # missing are named so the planner looks for another step for them
    if not failure_reasons:
        # the sentences after the opener and the notes, on the values still
        # missing and where the results go
        closing_sentences = []
        still_missing_counts = {
            column_result['column']: column_result['cells_not_filled_count']
            for column_result in column_results
            if column_result['cells_not_filled_count']
        }
        # a web lookup that tested only a sample of keys estimates its
        # counts, so the action says "About 47 values" instead of "47 values"
        is_estimate = any(
            # we are dealing with a sample only when the values that were
            # looked up are fewer than the full values to be looked up
            column_result.get('missing_values_tested', 0)
            < column_result.get('missing_values_to_look_up', 0)
            for column_result in column_results
        )
        if still_missing_counts:
            per_column_text = ', '.join(
                f'{count:,} in `{column}`'
                for column, count in still_missing_counts.items()
            )
            still_missing_count = sum(still_missing_counts.values())
            # one value still missing reads in the singular, e.g. "1 value
            # is still missing ... fill it", estimated or not
            is_one_value = still_missing_count == 1
            values_text = (
                '1 value is'
                if is_one_value
                else f'{still_missing_count:,} values are'
            )
            them_text = 'it' if is_one_value else 'them'
            closing_sentences.append(
                f'{"About " if is_estimate else ""}{values_text} still '
                f'missing after this step: {per_column_text}.'
            )
            # a target compute step leaves values with empty inputs that an
            # earlier step may fill, e.g. "3 of them have an empty
            # `unit_price` or `quantity`. ..."; 0 for the other strategies
            input_empty_count = (
                sum(
                    column_result.get('causes', {}).get(
                        'formula input empty', 0
                    )
                    for column_result in column_results
                )
                if strategy == 'target_compute'
                else 0
            )
            if input_empty_count:
                # every input column empty in at least one missing cell of
                # any target column, each once, e.g. ["unit_price",
                # "quantity", "cost_basis"]
                empty_input_columns = list(
                    dict.fromkeys(
                        name
                        for column_result in column_results
                        for name in column_result.get('empty_inputs', {})
                    )
                )
                empty_inputs_text = _join_column_names(
                    empty_input_columns, conjunction='or'
                )
                # e.g. "3 of them have an empty `cost_basis`", or "It has an
                # empty `cost_basis`" for the one value still missing
                has_empty_text = (
                    'It has'
                    if is_one_value
                    else f'{input_empty_count:,} of them '
                    f'{"has" if input_empty_count == 1 else "have"}'
                )
                inputs_text = (
                    'this input'
                    if len(empty_input_columns) == 1
                    else 'these inputs'
                )
                closing_sentences.append(
                    f'{has_empty_text} an empty {empty_inputs_text}. Explore '
                    f'whether another step can fill {inputs_text}. If one '
                    'can, plan and check it, then check this step again with '
                    'its id in `depends_on`.'
                )
            # the values still missing for another reason than an empty
            # input, all of them for the other strategies
            other_missing_count = still_missing_count - input_empty_count
            sends_one_request = strategy == 'web_lookup' and (
                _sends_one_request(request_template or '')
            )
            if strategy == 'web_lookup':
                keys_left_text = _write_web_keys_left_text(column_results)
            # a page or API response (one request for all keys) left one
            # value, so one key is left and there is nothing to count
            if sends_one_request and is_one_value:
                closing_sentences.append(
                    'Check a step with one request per key value for it.'
                )
            # a page or API response left several values; few keys are
            # cheap to request one by one, many need a source listing them
            elif sends_one_request:
                closing_sentences.append(
                    f'{keys_left_text} With 20 or fewer, check a step with '
                    'one request per key value for all of them. With more, '
                    'look for one page or API response that lists most of '
                    'them.'
                )
            # a web step that sends more than one request is a request per
            # key value, and the prompt allows at most two of them for the
            # same still missing values
            elif strategy == 'web_lookup':
                closing_sentences.append(
                    f'This step already sent one request per key value for '
                    f'{them_text}, and {keys_left_text[0].lower()}'
                    f'{keys_left_text[1:]} Check at most one more step with '
                    'one request per key value and a different query or URL.'
                )
            # join, lookup and compute steps whose still missing values all
            # have another cause than an empty formula input
            elif other_missing_count == still_missing_count:
                closing_sentences.append(
                    f'Check whether another step can fill {them_text}. If '
                    'one can, plan it.'
                )
            elif other_missing_count:
                closing_sentences.append(
                    'Check whether another step can fill the other '
                    f'{other_missing_count:,}. If one can, plan it.'
                )
            stays_text = (
                'it stays missing and needs'
                if is_one_value
                else 'they stay missing and need'
            )
            closing_sentences.append(
                f'If none can, {stays_text} nothing more from you. Do not add '
                f'{them_text} to `columns_not_filled`, which is only for '
                'columns where no step fills a single missing value.'
            )
        # the summary holds counted evidence for the step's observation
        # fields, along with what the planner found while exploring
        closing_sentences.append(
            "Include this check's results in the step's "
            '`target_observations` and `source_observations`, along with '
            'what you found while exploring.'
        )
        closing_text = ' '.join(closing_sentences)
        # with notes the step passed but can likely be made better or
        # cheaper, so the opener asks the planner to read them first, and
        # opener, notes and the rest are paragraphs of their own
        if notes:
            opener = (
                'This step passed the check, but it can likely be improved. '
                'Read the notes that follow and improve the step where you '
                'can.'
            )
            return 'passed', '\n\n'.join([opener, notes, closing_text])
        return (
            'passed',
            f'This step can go into your plan unchanged. {closing_text}',
        )

    # --- Failed ---
    # columns with nothing left leave the step with their own sentences, so
    # the advice below covers only the columns that failed for their own
    # reason
    for column in nothing_left_reasons:
        del failure_reasons[column]
    if not failure_reasons:
        nothing_left_text = ' '.join(
            f'{reason}.' for reason in nothing_left_reasons.values()
        )
        # every column of the step has nothing left, so the step leaves the
        # plan
        if len(nothing_left_reasons) == len(column_results):
            return 'failed', (
                f'This step has nothing left to fill. {nothing_left_text} '
                'Leave it out of your plan.'
            )
        # the other columns passed, so only these columns leave the step
        nothing_left_columns_text = _join_column_names(
            list(nothing_left_reasons), conjunction='and'
        )
        verb = 'has' if len(nothing_left_reasons) == 1 else 'have'
        return 'failed', (
            f'{nothing_left_columns_text} {verb} nothing left to fill in this '
            f'step. {nothing_left_text} Take {nothing_left_columns_text} out '
            'of this step and call this check again with the other columns.'
        )
    # other columns failed too, so each column with nothing left is named
    # and taken out first, e.g. "step_1 already fills every missing value in
    # `quantity`, so take it out of this step. "
    take_out_text = ''.join(
        f'{reason}, so take the column out of this step. '
        for reason in nothing_left_reasons.values()
    )
    failed_columns_text = ', '.join(f'`{column}`' for column in failure_reasons)
    reasons_text = ' '.join(failure_reasons.values())
    # every column that still had missing values failed
    every_column_failed = len(failure_reasons) == len(column_results) - len(
        nothing_left_reasons
    )
    # the last sentence of every failed action, so the planner records a
    # column as not fillable only when it has no way to fill it
    not_fillable_text = (
        'Only when you find no other way to fill a column, plan no step for '
        'it and record it in `columns_not_filled`, with its line from this '
        "check's summary as its reason."
    )

    # a target compute column can be fixed in two ways, so the action
    # names the fixes that fit its failed columns, then the option to take
    # them out, then the other ways
    if strategy == 'target_compute':
        failed_results = [
            column_result
            for column_result in column_results
            if column_result['column'] in failure_reasons
        ]
        # True if a target column fails this check because none of its
        # missing values can be filled, and some of these rows have at least
        # one empty input column
        has_empty_inputs = any(
            column_result['filled'] == 0
            and 'formula input empty' in column_result.get('causes', {})
            for column_result in failed_results
        )
        # True if a target column fails this check because its formula
        # computes values that disagree with the known ones, or computes no
        # value where the column is missing although every input has a value
        has_wrong_formula = any(
            column_result['column'] in columns_with_disagreeing_known_values
            or 'formula gives no value' in column_result.get('causes', {})
            for column_result in failed_results
        )
        fix_sentences = []
        if has_empty_inputs:
            fix_sentences.append(
                'For a column with empty inputs, add another step that fills '
                "those inputs first, then name it in this step's `depends_on`."
            )
        if has_wrong_formula:
            fix_sentences.append(
                'For a column whose formula gives no value or wrong values, '
                'correct its formula in this step.'
            )
        sentences_if_check_failed = [
            (
                f'{step_name.capitalize()} does not give the values of '
                f'{failed_columns_text}.'
                if every_column_failed
                else f'{failed_columns_text} cannot be filled this way.'
            ),
            reasons_text,
        ]
        if fix_sentences:
            sentences_if_check_failed.append(
                'Depending on what the target and the sources hold, '
                f'{"these fixes" if len(fix_sentences) > 1 else "this fix"} '
                'may work:'
            )
            sentences_if_check_failed.extend(fix_sentences)
        # with some columns passing, the failed ones can also leave the step
        if not every_column_failed:
            passed_columns = [
                column_result['column']
                for column_result in column_results
                if column_result['column'] not in failure_reasons
                and column_result['column'] not in nothing_left_reasons
            ]
            sentences_if_check_failed.append(
                f'Alternatively, take {failed_columns_text} out of this step '
                'and call this check again with only '
                f'{_join_column_names(passed_columns, conjunction="and")} in '
                '`target_columns`.'
            )
        sentences_if_check_failed.extend(
            [
                'If this target compute step cannot be fixed for a column, '
                f'look for another strategy to fill it: {other_ways}.',
                'Try a fix or another strategy only when your exploration '
                'suggests it can work.',
                not_fillable_text,
            ]
        )
        return 'failed', take_out_text + ' '.join(sentences_if_check_failed)

    # every column failed, so the planner looks for another way to fill
    # them and records a column as not fillable only when there is none
    if every_column_failed:
        # "fill it" for one failed column, "fill them" for several
        failed_columns_word = 'it' if len(failure_reasons) == 1 else 'them'
        return 'failed', (
            f'{take_out_text}{step_name.capitalize()} does not give the '
            f'values of {failed_columns_text}. {reasons_text} Look for '
            f'another way to fill {failed_columns_word}: {other_ways}, and '
            f'check that step. {not_fillable_text}'
        )
    # some columns failed, so the planner checks the step again without
    # them and looks for another way to fill the failed ones
    return 'failed', (
        f'{take_out_text}{failed_columns_text} cannot be filled this way. '
        f'{reasons_text} Take {failed_columns_text} out of this step and call '
        'this check again with the other columns. Then look for another way '
        f'to fill {failed_columns_text}: {other_ways}. {not_fillable_text}'
    )


def _read_row_causes(row: dict, target_columns: list[str]) -> dict[str, str]:
    """Read why a picked row's cells stay empty after the step.

    Args:
        row: A picked row with a "__cause_<column>" column per target
            column, which holds the cause where the step leaves the cell
            empty and null elsewhere, e.g. {"department_id": "D12",
            "manager_name": None, "__cause_manager_name": "target key not
            in source"}.
        target_columns: The target columns the step fills.

    Returns:
        Per target column the step leaves empty in this row its cause, e.g.
        {"manager_name": "target key not in source"}.
    """
    return {
        column: row[f'__cause_{column}']
        for column in target_columns
        if row[f'__cause_{column}'] is not None
    }


def _pick_still_missing_rows(
    rows_with_causes_lf: pl.LazyFrame,
    target_columns: list[str],
    example_target_columns: list[str],
    key_columns: list[str],
    example_builder_columns: list[str],
    causes: tuple[str, ...],
) -> list[dict]:
    """Pick rows a step leaves empty, every cause in at least one row.

    Args:
        rows_with_causes_lf: The target rows as the step sees them, with a
            "__cause_<column>" column per target column, which holds the
            cause where the step leaves the cell empty and null elsewhere.
        target_columns: The target columns the step fills.
        example_target_columns: The target dataset's columns an example
            shows in its "target" part, e.g. ["department_id",
            "manager_name"] for a join on department_id. The example's
            other part, e.g. the source values, follows from them.
        key_columns: The columns that make a row's key, for one row per
            key, or [] for a step without a key.
        example_builder_columns: The columns the tool's example builder
            reads from a row, e.g. for a join the key and target columns,
            the "__fill_<column>" values and the parent flags.
        causes: The step's causes, e.g. JOIN_NOT_FILLED_CAUSES; there are
            never more than 5.

    Returns:
        Up to 5 rows with at least one cause, in file order, as dicts of
        example_builder_columns and the cause columns. Each cause that
        some row has shows in at least one of them, and random rows with
        any cause make up the five.
    """
    cause_columns = [f'__cause_{column}' for column in target_columns]
    # True in a row where the step leaves at least one target cell empty
    leaves_a_cell_empty = pl.any_horizontal(
        pl.col(cause_column).is_not_null() for cause_column in cause_columns
    )
    # the rows the step leaves a cell empty in, numbered in file order, so
    # the picks can be told apart and returned in that order
    candidates_lf = rows_with_causes_lf.with_row_index('__row_number').filter(
        leaves_a_cell_empty
    )
    # two rows with the same values in example_target_columns give the same
    # example, target part and the rest alike, so only the first is kept
    candidates_lf = candidates_lf.unique(
        subset=example_target_columns, keep='first', maintain_order=True
    )
    # with at least five keys among the candidates, only the first row of
    # each key stays, so the five examples show five different keys; with
    # fewer keys every candidate stays, so five rows can still be shown
    if key_columns:
        one_row_per_key_lf = candidates_lf.unique(
            subset=key_columns, keep='first', maintain_order=True
        )
        key_count = one_row_per_key_lf.select(pl.len()).collect().item()
        if key_count >= CHECK_EXAMPLE_ROW_COUNT:
            candidates_lf = one_row_per_key_lf
    # the candidates with only the columns the picks and the examples need,
    # e.g. __row_number, department_id, manager_name, __fill_manager_name,
    # __cause_manager_name; dict.fromkeys drops a column named twice
    candidates_df = candidates_lf.select(
        '__row_number',
        *dict.fromkeys([*example_builder_columns, *cause_columns]),
    ).collect()

    # TODO: the five rows cover every cause once, then fill up at random,
    # so a rare cause shows as often as a common one; showing causes in
    # proportion to their counts may tell the planner agent more
    # one random row per cause that some row has, so every cause shows
    picked_numbers: list[int] = []
    for cause in causes:
        # the rows not picked yet with this cause in any target column
        cause_rows_df = candidates_df.filter(
            pl.any_horizontal(
                pl.col(cause_column) == cause for cause_column in cause_columns
            ),
            ~pl.col('__row_number').is_in(picked_numbers),
        )
        # when rows with this cause are left, draw one at random and add
        # its row number to the picks
        if cause_rows_df.height:
            picked_numbers.append(cause_rows_df.sample(n=1)['__row_number'][0])
    # the candidates not picked yet, with any cause, which fill up the five
    unpicked_candidates_df = candidates_df.filter(
        ~pl.col('__row_number').is_in(picked_numbers)
    )
    # the rows still needed for five, or all unpicked candidates when there
    # are fewer
    fill_up_count = min(
        CHECK_EXAMPLE_ROW_COUNT - len(picked_numbers),
        unpicked_candidates_df.height,
    )
    picked_numbers += unpicked_candidates_df.sample(n=fill_up_count)[
        '__row_number'
    ].to_list()

    # the picked rows in file order, without their number
    return (
        candidates_df.filter(pl.col('__row_number').is_in(picked_numbers))
        .sort('__row_number')
        .drop('__row_number')
        .to_dicts()
    )


def _pick_rows_column_by_column(
    rows_df: pl.DataFrame,
    conditions: list[pl.Expr],
    row_count: int,
) -> list[dict[str, Any]]:
    """Pick rows taking the columns in turn, so each column shows up.

    Args:
        rows_df: The rows to pick from, one per tested key, in random order.
        conditions: One filter per target column, which a row passes when
            it is a good example for that column. E.g. for filled examples,
            a key whose `context_window_tokens` is missing and was found on
            the web.
        row_count: The most rows to pick, e.g. 5.

    Returns:
        Up to row_count rows as dicts, each key once, in the order picked.
        With columns A and B the first row shows A, the second B, the third
        A again, as long as rows qualify.
    """
    # each row with a number and one true or false flag per column, telling
    # whether the row can show that column, so each turn filters on a flag
    flag_columns = [f'__shows_{index}' for index in range(len(conditions))]
    flagged_rows_df = rows_df.with_row_index('__row_number').with_columns(
        condition.alias(flag_column)
        for condition, flag_column in zip(conditions, flag_columns)
    )
    picked_numbers: list[int] = []
    # each pass gives every column one turn; a pass that picks nothing ends
    # the picking, since no column has a row left
    while len(picked_numbers) < row_count:
        picked_in_pass = False
        for flag_column in flag_columns:
            if len(picked_numbers) == row_count:
                break
            candidates_df = flagged_rows_df.filter(
                pl.col(flag_column)
                & ~pl.col('__row_number').is_in(picked_numbers)
            )
            # the rows come in random order, so the first is a random pick
            if candidates_df.height:
                picked_numbers.append(candidates_df['__row_number'][0])
                picked_in_pass = True
        if not picked_in_pass:
            break

    # the picked rows by their number, without the number and the flags,
    # e.g. {3: {"model_slug": "claude-opus-5-5", ...}}
    helper_columns = {'__row_number', *flag_columns}
    picked_rows_df = flagged_rows_df.filter(
        pl.col('__row_number').is_in(picked_numbers)
    )
    picked_rows_by_number = {}
    for row in picked_rows_df.iter_rows(named=True):
        picked_rows_by_number[row['__row_number']] = {
            name: value
            for name, value in row.items()
            if name not in helper_columns
        }
    # in the order picked, so the shown columns take turns
    return [picked_rows_by_number[number] for number in picked_numbers]
