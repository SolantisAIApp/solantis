"""The counts and names of a plan and of a finished run, per step, column
and source."""

import logging
import re
from collections.abc import Sequence
from typing import Any, Optional

import polars as pl

from solantis_mvp.worker.constants import (
    NO_LEFT_EMPTY_REASON,
    PUBLIC_WEB_HANDLE,
    TARGET_INTERNAL_HANDLE,
)
from solantis_mvp.worker.helpers.text_formatting import find_error_line
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import (
    WEB_LIMIT_CAUSES,
    EnrichedPlan,
    EnrichedStep,
    WebLimit,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.state import UncommittedFills
from solantis_mvp.worker.schemas.step_execution import StepStatus
from solantis_mvp.worker.schemas.user_plan import (
    ColumnFacts,
    ColumnFill,
    LeftEmptyFacts,
    NotFilledCause,
    PlanFacts,
    ResultCause,
    ResultColumnFill,
    ResultEmptyCause,
    ResultFacts,
    ResultLeftEmpty,
    ResultStatus,
    ResultStepFacts,
    SourceFacts,
    StepColumnFacts,
    StepFacts,
    UserPlan,
    format_count,
)
from solantis_mvp.worker.tools.step_checks.check_web_lookup import (
    WEB_LIMIT_TEXTS,
)
from solantis_operators.web_lookup.extract import MAX_PAGE_READS
from solantis_operators.web_lookup.fetch import DEFAULT_MAX_WEB_REQUESTS

log = logging.getLogger('solantis.graph')

# the names the frontend shows for the target and the web
TARGET_SOURCE_NAME = 'your target dataset'
WEB_SOURCE_NAME = 'the web'

# why each web limit exists, in the words the user reads in the result
# summary and in the plan review tooltip
WEB_LIMIT_REASONS: dict[WebLimit, str] = {
    'web_requests': (
        f'I send at most {DEFAULT_MAX_WEB_REQUESTS} web requests per step, to '
        'keep Solantis free.'
    ),
    'page_reads': (
        f'I read at most {MAX_PAGE_READS} web pages per step, to keep '
        'Solantis free.'
    ),
}
# the web limit of each web limit cause, e.g. "over web request limit" ->
# "web_requests"
LIMITS_BY_CAUSE: dict[str, WebLimit] = {
    cause: web_limit for web_limit, cause in WEB_LIMIT_CAUSES.items()
}

# what a step of each strategy does, for a step title without plan review
STRATEGY_VERBS = {
    'source_join': 'Match',
    'target_lookup': 'Copy',
    'target_compute': 'Calculate',
    'web_lookup': 'Look up',
}
# the reasons the merge and the confidence scorer refuse a value, for which
# the cell stays empty; a value written to a cell that was never missing is
# the user's own value and leaves nothing empty
REFUSAL_REASONS = (
    'no_source_annotation',
    'wrong_dtype',
    'unknown_source',
    'value_not_in_source',
    'source_lookup_failed',
)
# the summary's words for each cause, completing "For 24 of them, ..." or
# standing alone when one cause covers the whole entry. A step's number
# fills {step}, a web limit's text {limit}, the step's source {source} and
# its input columns {inputs}
CAUSE_PHRASES: dict[str, str] = {
    'target key empty': 'the column used to match them is empty',
    'target key not in source': 'their key is not in {source}',
    'matched source cell empty': 'the matching row of {source} has no value',
    'matched source rows disagree': 'the matching rows of {source} disagree',
    'no other row with the same key has a value': (
        'no other row with the same key has a value'
    ),
    'other rows with the same key disagree': (
        'the other rows with the same key disagree'
    ),
    'row excluded by step filter': (
        'the row is outside the rows the step looks up'
    ),
    'over web request limit': 'step {step} reached its limit of {limit}',
    'over page read limit': 'step {step} reached its limit of {limit}',
    'no web page returned': 'the web returned no page',
    'value not found in web source': (
        'the web page I read does not hold the value'
    ),
    'formula input empty': (
        '{inputs} is empty in these rows, so the formula has nothing to work '
        'with'
    ),
    'formula gives no value': 'the formula gives no value',
    'no_source_annotation': (
        "I found the value but didn't record where it came from, so I left "
        'it empty'
    ),
    'wrong_dtype': (
        "the value I found didn't fit the column, so I left it empty"
    ),
    'unknown_source': (
        "I couldn't check the value I found against its source, so I left "
        'it empty'
    ),
    'value_not_in_source': (
        "I couldn't find the value I found in its source, so I left it empty"
    ),
    'source_lookup_failed': (
        "I couldn't check the value I found against its source, so I left "
        'it empty'
    ),
    'step failed': 'step {step} failed',
    'step did not run': "step {step} didn't run",
    'not recorded': "I couldn't confirm why",
}
# the tag the page shows on a step's title, by its status
STATUS_TAGS: dict[str, str] = {
    'completed': '',
    'failed': ' [Failed]',
    'skipped': " [Didn't run]",
}


def replace_source_handles(
    plan_json: str, sources_metadata: list[SourceMetadata]
) -> str:
    """Replace every source handle in a plan with the name the user knows.

    Args:
        plan_json: The plan as JSON, using source handles in its text.
        sources_metadata: The uploaded sources, plus the entry for the
            target itself with handle target_internal, which is skipped.

    Returns:
        The same JSON with each handle replaced wherever it stands as a
        whole word, e.g. "inventory_stock_levels" by "supplier_catalog.csv",
        "target_internal" by "your target dataset" and "public_web" by
        "the web", and the key `source_handle` renamed to `source`.
    """
    # the two handles that are the same in every plan
    names_by_handle = {
        TARGET_INTERNAL_HANDLE: TARGET_SOURCE_NAME,
        PUBLIC_WEB_HANDLE: WEB_SOURCE_NAME,
    }
    # add the handle of each uploaded file with its file name; the plan
    # names a file by its semantic handle when the profiler set one
    for source in sources_metadata:
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        handle = source.semantic_handle or source.source_handle
        names_by_handle[handle] = source.original_filename
    # the handles longest first, so "sales_2024" is matched before "sales"
    handles = sorted(names_by_handle, key=len, reverse=True)
    # matches any handle standing as a whole word, e.g. "catalog" in "FROM
    # catalog)" but not in "catalog_price" or "catalogue"
    pattern = (
        r'(?<![A-Za-z0-9_])('
        + '|'.join(re.escape(handle) for handle in handles)
        + r')(?![A-Za-z0-9_])'
    )
    # replaces every matched handle with its file name in one pass over the
    # plan, so an inserted file name is never matched again
    plan_json = re.sub(
        pattern, lambda match: names_by_handle[match.group(1)], plan_json
    )
    # handles mean nothing to the translator, so the plan it gets names the
    # source right away: the key `source_handle` becomes `source`
    return plan_json.replace('"source_handle":', '"source":')


def build_plan_facts(
    plan: EnrichedPlan,
    report: MissingValueReport,
    sources_metadata: list[SourceMetadata],
) -> PlanFacts:
    """Build every number and name the plan review page needs from the plan.

    Each step is numbered in plan order. For every column of the missing
    value report, the values it misses are followed through the steps in
    plan order: a step that fills the column leaves what its not_filled
    entry for the column says, and fills the rest. What remains after the
    last step stays empty with that step's reason; a column no step fills
    stays empty with the reason from columns_not_filled.

    Args:
        plan: The planner's plan, e.g. one step that joins the supplier
            catalog to fill unit_price_usd.
        report: The missing value report of the target dataset, e.g.
            unit_price_usd missing 5 values.
        sources_metadata: The uploaded sources, plus the entry for the
            target itself with handle target_internal, which is skipped.

    Returns:
        The plan facts, e.g. for inventory 16 missing, 13 filled and 3
        left empty in supplier_code with the planner's reason.
    """
    # --- 1. Set up what the sections below share
    # step id -> step number; a step's number is its position in the plan,
    # starting at 1
    step_numbers = {}
    for number, step in enumerate(plan.steps, start=1):
        step_numbers[step.step_id] = number
    # column -> values missing in the target dataset; the missing values are
    # the columns the missing value report lists, with their null counts
    missing_by_column = {}
    for report_column in report.columns:
        missing_by_column[report_column.name] = report_column.null_count
    # column -> values still missing, updated after each step that fills
    # the column
    still_missing_by_column = dict(missing_by_column)
    # column -> the last step that fills it and that step's causes for what
    # stays empty, e.g. {"price": ("step_2", [NotFilledCause(cause="target
    # key empty", count=3)])}
    last_step_by_column: dict[str, tuple[str, list[NotFilledCause]]] = {}

    # --- 2. Collect facts per step: what it fills in each of its columns
    steps = []
    for step in plan.steps:
        # target column -> the step's not_filled entry for it, which holds
        # how many of the column's missing values the step leaves empty and
        # why
        unfilled_by_column = {}
        # one not_filled entry per target column of the step, from its check
        for not_filled_entry in step.not_filled:
            unfilled_by_column[not_filled_entry.column] = not_filled_entry

        columns_filled = []
        for column in step.target_columns:
            # values of the column still missing when this step runs
            missing_before = still_missing_by_column.get(column, 0)
            unfilled = unfilled_by_column.get(column)
            # values of the column still missing after this step: the
            # step's not_filled count, or all of them when the step has no
            # not_filled entry for the column
            missing_after = (
                unfilled.cells_not_filled_count if unfilled else missing_before
            )
            # the step cannot leave more empty than was missing before it
            if missing_after > missing_before:
                log.warning(
                    '⚠️ [plan_translator] %s says %d %s values stay empty, but '
                    'only %d were missing before it; its fill is set to 0',
                    step.step_id,
                    missing_after,
                    column,
                    missing_before,
                )
                missing_after = missing_before
            not_filled_causes = []
            # the step leaves values of this column empty, so its check gave
            # the causes for them
            if unfilled and missing_after > 0:
                # the cause names ordered by their cell counts, the cause
                # with the most cells first
                for cause, count in sorted(
                    unfilled.causes.items(),
                    key=lambda cause_count: cause_count[1],
                    reverse=True,
                ):
                    not_filled_causes.append(
                        NotFilledCause(cause=cause, count=count)
                    )
            columns_filled.append(
                StepColumnFacts(
                    column=column,
                    missing_before=missing_before,
                    filled=missing_before - missing_after,
                    missing_after=missing_after,
                    not_filled_causes=not_filled_causes,
                    estimated=unfilled.estimated if unfilled else False,
                )
            )
            still_missing_by_column[column] = missing_after
            last_step_by_column[column] = (step.step_id, not_filled_causes)

        # the numbers of the steps this step runs after, e.g. [2, 3]; a
        # depends_on id the plan has no step for is left out
        waits_for_steps = []
        for depends_on_id in step.depends_on:
            if depends_on_id in step_numbers:
                waits_for_steps.append(step_numbers[depends_on_id])

        steps.append(
            StepFacts(
                step_id=step.step_id,
                step_number=step_numbers[step.step_id],
                waits_for_steps=waits_for_steps,
                columns_filled=columns_filled,
                leaves_values_empty=any(
                    column_facts.missing_after > 0
                    for column_facts in columns_filled
                ),
            )
        )

    # --- 3. Collect facts per column: what all steps fill and what stays
    # empty, in report order
    # column -> the planner's reason, for the columns no step fills
    no_step_reason_by_column = {}
    for unfilled_column in plan.columns_not_filled:
        no_step_reason_by_column[unfilled_column.column] = (
            unfilled_column.reason
        )

    columns = []
    left_empty = []
    for column, count in missing_by_column.items():
        # values of the column still missing after the last step
        missing_after = still_missing_by_column[column]
        columns.append(
            ColumnFacts(
                column=column,
                missing=count,
                filled=count - missing_after,
                left_empty=missing_after,
            )
        )
        # a column the steps fill completely has nothing left empty
        if missing_after == 0:
            continue
        # what stays empty takes the causes of the last step that fills the
        # column, or the reason from columns_not_filled when no step fills it
        if column in last_step_by_column:
            from_step, partial_fill_causes = last_step_by_column[column]
            column_not_filled_reason = None
        else:
            from_step = None
            partial_fill_causes = []
            column_not_filled_reason = no_step_reason_by_column.get(
                column, NO_LEFT_EMPTY_REASON
            )
        left_empty.append(
            LeftEmptyFacts(
                column=column,
                count=missing_after,
                from_step=from_step,
                partial_fill_causes=partial_fill_causes,
                column_not_filled_reason=column_not_filled_reason,
            )
        )

    # --- 4. Collect facts per source: the target, each uploaded file and
    # the web, and which steps read each
    # source handle -> the numbers of the steps that read it, e.g.
    # {"catalog": [1, 3]}
    steps_by_handle: dict[str, list[int]] = {}
    for step in plan.steps:
        steps_by_handle.setdefault(step.source_handle, []).append(
            step_numbers[step.step_id]
        )

    sources = []
    # the target is listed only when a step reads it
    if TARGET_INTERNAL_HANDLE in steps_by_handle:
        sources.append(
            SourceFacts(
                source_name=TARGET_SOURCE_NAME,
                kind='target',
                used=True,
                used_by_steps=steps_by_handle[TARGET_INTERNAL_HANDLE],
                description=None,
            )
        )
    # every uploaded file is listed, used or not
    for source in sources_metadata:
        # the target's own entry in the metadata is not an uploaded file
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        # the plan names a file by its semantic handle when the profiler
        # set one
        handle = source.semantic_handle or source.source_handle
        used_by_steps = steps_by_handle.get(handle, [])
        sources.append(
            SourceFacts(
                source_name=source.original_filename,
                kind='file',
                used=bool(used_by_steps),
                used_by_steps=used_by_steps,
                description=source.description,
            )
        )
    # the web is listed only when a step reads it
    if PUBLIC_WEB_HANDLE in steps_by_handle:
        sources.append(
            SourceFacts(
                source_name=WEB_SOURCE_NAME,
                kind='web',
                used=True,
                used_by_steps=steps_by_handle[PUBLIC_WEB_HANDLE],
                description=None,
            )
        )

    # --- 5. Add up the totals over all columns
    filled_total = sum(column.filled for column in columns)
    left_empty_total = sum(column.left_empty for column in columns)
    return PlanFacts(
        missing_total=filled_total + left_empty_total,
        filled_total=filled_total,
        left_empty_total=left_empty_total,
        columns=columns,
        steps=steps,
        left_empty=left_empty,
        sources=sources,
    )


def build_column_fills(
    step_facts: StepFacts, missing_by_column: dict[str, int]
) -> list[ColumnFill]:
    """Build the Columns filled lines of one step for the plan review page.

    Args:
        step_facts: The step's facts, with what it fills per column and
            the causes of what it leaves empty.
        missing_by_column: Values missing per column before any step, e.g.
            {"price": 5}.

    Returns:
        One line per column the step fills, with its filled and missing
        counts and the values a web limit leaves empty, e.g.
        [ColumnFill(column="ceo_name", filled=100, missing=150,
        estimated=True, over_limit=50, limit="web_requests")].
    """
    column_fills = []
    for column in step_facts.columns_filled:
        # cause -> count of what the step leaves empty in this column
        cause_counts = {
            not_filled.cause: not_filled.count
            for not_filled in column.not_filled_causes
        }
        # the limit the column's cells reached, the page read limit first,
        # since a page step reaches it before its web request limit
        limit: Optional[WebLimit] = None
        web_limits: tuple[WebLimit, ...] = ('page_reads', 'web_requests')
        for web_limit in web_limits:
            if cause_counts.get(WEB_LIMIT_CAUSES[web_limit]):
                limit = web_limit
                break
        column_fills.append(
            ColumnFill(
                column=column.column,
                filled=column.filled,
                missing=missing_by_column.get(
                    column.column, column.missing_before
                ),
                estimated=column.estimated,
                over_limit=sum(
                    cause_counts.get(cause, 0)
                    for cause in WEB_LIMIT_CAUSES.values()
                ),
                limit=limit,
            )
        )
    return column_fills


def join_words(words: Sequence[str], last_word: str = 'and') -> str:
    """Join words the way a sentence lists them.

    Args:
        words: The words, e.g. ["`price`", "`stock`", "`city`"].
        last_word: The word before the last one, "and" or "or".

    Returns:
        The words joined with commas and the last word, e.g. "`price`,
        `stock` and `city`"; "" for no words.
    """
    if len(words) <= 1:
        joined = ''.join(words)
    else:
        joined = ', '.join(words[:-1]) + f' {last_word} ' + words[-1]
    return joined


def write_step_title(step: EnrichedStep, source_name: str) -> str:
    """Write a step's title from its strategy and columns.

    Args:
        step: The step.
        source_name: Its source as the user knows it.

    Returns:
        A title like the plan review titles, e.g. "Look up `ceo_name` on
        the web" or "Match `catalog.csv` to fill `price`".
    """
    columns = join_words([f'`{column}`' for column in step.target_columns])
    verb = STRATEGY_VERBS.get(step.strategy, 'Fill')
    if step.strategy == 'source_join':
        title = f'{verb} `{source_name}` to fill {columns}'
    elif step.strategy == 'web_lookup':
        title = f'{verb} {columns} on the web'
    elif step.strategy == 'target_lookup':
        title = f'{verb} {columns} from other rows'
    else:
        title = f'{verb} {columns}'
    return title


def add_empty_cause(
    causes: list[ResultEmptyCause],
    remaining_by_column: dict[str, int],
    column: str,
    cause: ResultCause,
    count: int,
    step_number: Optional[int] = None,
    reason: Optional[str] = None,
) -> None:
    """Explain values of a column that are still unexplained with a cause.

    The cause covers at most the values of the column still unexplained,
    so the causes of a column never add up to more than it left empty.

    Args:
        causes: The column's causes, which the new cause is added to.
        remaining_by_column: Per column, its empty values no cause explains
            yet; the column's count goes down by what the cause covers.
        column: The column.
        cause: The cause.
        count: How many values the cause covers, as counted.
        step_number: The step the cause belongs to, if any.
        reason: The words the summary gives for the cause, if any.
    """
    covered = min(count, remaining_by_column[column])
    if covered <= 0:
        return
    causes.append(
        ResultEmptyCause(
            cause=cause,
            count=covered,
            step_number=step_number,
            reason=reason,
        )
    )
    remaining_by_column[column] -= covered


def build_result_facts(
    plan: EnrichedPlan,
    user_plan: Optional[UserPlan],
    step_statuses: Sequence[StepStatus],
    uncommitted_fills: Sequence[UncommittedFills],
    report: MissingValueReport,
    scored_df: pl.DataFrame,
    run_stats: dict[str, Any],
    sources_metadata: list[SourceMetadata],
) -> ResultFacts:
    """Build every number and name the result summary needs from the run.

    Filled values are counted in the scored dataset per column and recorded
    source, and each count goes to the step that fills that column from
    that source. Empty values are counted in the scored dataset per column
    and explained by the causes the run backs first: values the confidence
    scorer or the merge refused, the web limits, a step that failed or
    didn't run. The causes the step's check found before the run explain the
    rest, and what no cause explains is "not recorded".

    Args:
        plan: The plan the run carried out.
        user_plan: The plan as the user reviewed it, for the step titles;
            None when no plan review was written.
        step_statuses: Every step's status at the end of the run.
        uncommitted_fills: The values the merge and the confidence scorer
            refused, per column and reason.
        report: The missing value report of the target before the run.
        scored_dataset: The dataset the confidence scorer wrote, with its
            `confidence_evidence` and `source` columns.
        run_stats: The run's statistics from the scored dataset.
        sources_metadata: The uploaded sources, plus the target itself.

    Returns:
        The result facts, e.g. 10,929 of 12,823 values filled, 8,000 of
        them by step 1 from the web, and 500 `unit_price` values left empty
        because no step fills the column.
    """
    # --- 1. Set up the names and numbers the sections below share
    # each handle and file name -> the source's name as the user knows it
    names_by_handle = {
        TARGET_INTERNAL_HANDLE: TARGET_SOURCE_NAME,
        PUBLIC_WEB_HANDLE: WEB_SOURCE_NAME,
    }
    for source in sources_metadata:
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        for handle in (
            source.source_handle,
            source.semantic_handle,
            source.original_filename,
        ):
            if handle:
                names_by_handle[handle] = source.original_filename
    step_numbers = {
        step.step_id: number for number, step in enumerate(plan.steps, 1)
    }
    source_names_by_step = {
        step.step_id: names_by_handle.get(
            step.source_handle, step.source_handle
        )
        for step in plan.steps
    }
    statuses_by_step = {status.step_id: status for status in step_statuses}
    # step number -> the title the user read in plan review
    titles_by_number = {}
    if user_plan is not None:
        for user_step in user_plan.fill_steps:
            titles_by_number[user_step.step_number] = user_step.step_title

    # --- 2. Decide each step's status, in plan order, so the steps a step
    # depends on are decided first
    result_statuses: dict[str, ResultStatus] = {}
    failed_dependencies_by_step: dict[str, list[int]] = {}
    for step in plan.steps:
        step_status = statuses_by_step.get(step.step_id)
        failed_dependencies = [
            step_numbers[dependency]
            for dependency in step.depends_on
            if result_statuses.get(dependency) in ('failed', 'skipped')
        ]
        if step_status is not None and step_status.status == 'completed':
            result_statuses[step.step_id] = 'completed'
            failed_dependencies = []
        elif failed_dependencies:
            result_statuses[step.step_id] = 'skipped'
        else:
            result_statuses[step.step_id] = 'failed'
        failed_dependencies_by_step[step.step_id] = failed_dependencies

    # --- 3. Count the filled values per column and recorded source
    # one row per filled cell: its row and column
    filled_lf = (
        scored_df.lazy()
        .select('solantis_idx', 'confidence_evidence')
        .explode('confidence_evidence', empty_as_null=True)
        .drop_nulls('confidence_evidence')
        .select(
            'solantis_idx',
            pl.col('confidence_evidence').struct.field('column'),
        )
    )
    # the source recorded for each filled cell, the first one when a cell
    # has several
    if 'source' in scored_df.columns:
        source_lf = (
            scored_df.lazy()
            .select('solantis_idx', 'source')
            .explode('source', empty_as_null=True)
            .drop_nulls('source')
            .select(
                'solantis_idx',
                pl.col('source').struct.field('column'),
                pl.col('source').struct.field('provenance'),
            )
            .unique(['solantis_idx', 'column'], keep='first')
        )
        filled_lf = filled_lf.join(
            source_lf, on=['solantis_idx', 'column'], how='left'
        )
    else:
        filled_lf = filled_lf.with_columns(
            pl.lit(None, dtype=pl.String).alias('provenance')
        )
    # one row per column and source, so a few rows for any dataset size
    fill_counts_df = (
        filled_lf.group_by('column', 'provenance')
        .len()
        .sort('column', 'provenance', nulls_last=True)
        .collect()
    )

    # --- 4. Give each count to the steps that fill its column from its
    # source, or to every step that fills the column when none matches
    fills_by_step: dict[str, list[ResultColumnFill]] = {
        step.step_id: [] for step in plan.steps
    }
    for fill_count in fill_counts_df.to_dicts():
        provenance = fill_count['provenance']
        source_name = (
            names_by_handle.get(provenance, provenance) if provenance else None
        )
        filling_steps = [
            step
            for step in plan.steps
            if fill_count['column'] in step.target_columns
        ]
        matched_steps = [
            step
            for step in filling_steps
            if source_names_by_step[step.step_id] == source_name
        ] or filling_steps
        if not matched_steps:
            log.warning(
                '⚠️ [result_translator] %d %s values filled, but no step '
                'fills the column',
                fill_count['len'],
                fill_count['column'],
            )
            continue
        matched_numbers = [step_numbers[step.step_id] for step in matched_steps]
        for step in matched_steps:
            fills_by_step[step.step_id].append(
                ResultColumnFill(
                    column=fill_count['column'],
                    filled=fill_count['len'],
                    shared_with_steps=[
                        number
                        for number in matched_numbers
                        if number != step_numbers[step.step_id]
                    ],
                )
            )

    # --- 5. Explain the empty values of each column, the causes the run
    # backs first
    report_columns = [column.name for column in report.columns]
    remaining_by_column: dict[str, int] = {}
    if report_columns:
        remaining_by_column = (
            scored_df.select(report_columns).null_count().row(0, named=True)
        )
    causes_by_column: dict[str, list[ResultEmptyCause]] = {
        column: [] for column in report_columns
    }
    # values the confidence scorer emptied, then values the merge refused,
    # added up per column and reason
    refused_counts: dict[tuple[bool, str, str], int] = {}
    for entry in uncommitted_fills:
        if (
            entry.reason not in REFUSAL_REASONS
            or entry.column not in remaining_by_column
        ):
            continue
        # the confidence scorer's entries have no step id and sort first
        key = (entry.step_id is not None, entry.column, entry.reason)
        refused_counts[key] = refused_counts.get(key, 0) + entry.count
    for (_, column, reason), count in sorted(refused_counts.items()):
        add_empty_cause(
            causes_by_column[column],
            remaining_by_column,
            column,
            reason,  # type: ignore[arg-type]
            count,
        )

    # the values a web lookup step skipped at a web limit, one count per
    # step; a step with several columns gets one entry for all of them
    group_entries: list[tuple[list[str], list[ResultEmptyCause]]] = []
    for step in plan.steps:
        step_status = statuses_by_step.get(step.step_id)
        if (
            step_status is None
            or not step_status.cells_over_limit
            or step_status.limit is None
        ):
            continue
        limit_cause = WEB_LIMIT_CAUSES[step_status.limit]
        limit_reason = WEB_LIMIT_REASONS[step_status.limit]
        limit_columns = [
            column
            for column in step.target_columns
            if column in remaining_by_column
        ]
        if len(limit_columns) == 1:
            add_empty_cause(
                causes_by_column[limit_columns[0]],
                remaining_by_column,
                limit_columns[0],
                limit_cause,
                step_status.cells_over_limit,
                step_numbers[step.step_id],
                limit_reason,
            )
            continue
        # the count covers the step's columns together, so it is taken from
        # them column by column
        uncovered = step_status.cells_over_limit
        covered = 0
        for column in limit_columns:
            taken = min(uncovered, remaining_by_column[column])
            remaining_by_column[column] -= taken
            uncovered -= taken
            covered += taken
        if covered:
            group_entries.append(
                (
                    limit_columns,
                    [
                        ResultEmptyCause(
                            cause=limit_cause,
                            count=covered,
                            step_number=step_numbers[step.step_id],
                            reason=limit_reason,
                        )
                    ],
                )
            )

    # the rest: a step that failed or didn't run, else the check's causes,
    # else the planner's reason for a column no step fills
    # the planner's reasons name sources by handle; the user knows the file
    no_step_reasons = {
        unfilled.column: replace_source_handles(
            unfilled.reason, sources_metadata
        )
        for unfilled in plan.columns_not_filled
    }
    for column in report_columns:
        if remaining_by_column[column] == 0:
            continue
        causes = causes_by_column[column]
        filling_steps = [
            step for step in plan.steps if column in step.target_columns
        ]
        broken_step = next(
            (
                step
                for step in filling_steps
                if result_statuses[step.step_id] != 'completed'
            ),
            None,
        )
        if broken_step is not None:
            add_empty_cause(
                causes,
                remaining_by_column,
                column,
                (
                    'step failed'
                    if result_statuses[broken_step.step_id] == 'failed'
                    else 'step did not run'
                ),
                remaining_by_column[column],
                step_numbers[broken_step.step_id],
            )
        elif filling_steps:
            last_step = filling_steps[-1]
            for not_filled in last_step.not_filled:
                if not_filled.column != column:
                    continue
                # most cells first; the web limits were counted by the run
                for cause, count in sorted(
                    not_filled.causes.items(),
                    key=lambda cause_count: cause_count[1],
                    reverse=True,
                ):
                    if cause in LIMITS_BY_CAUSE:
                        continue
                    add_empty_cause(
                        causes,
                        remaining_by_column,
                        column,
                        cause,
                        count,
                        step_numbers[last_step.step_id],
                    )
        else:
            add_empty_cause(
                causes,
                remaining_by_column,
                column,
                'no step fills the column',
                remaining_by_column[column],
                reason=no_step_reasons.get(column, NO_LEFT_EMPTY_REASON),
            )
        add_empty_cause(
            causes,
            remaining_by_column,
            column,
            'not recorded',
            remaining_by_column[column],
        )

    # one entry per column with empty values, plus one per web lookup step
    # with several columns, most values first
    entries = [
        ([column], causes)
        for column, causes in causes_by_column.items()
        if causes
    ] + group_entries
    entries.sort(
        key=lambda entry: sum(cause.count for cause in entry[1]),
        reverse=True,
    )
    left_empty = [
        ResultLeftEmpty(
            left_empty_id=f'empty_{number}',
            columns=columns,
            count=sum(cause.count for cause in causes),
            causes=causes,
        )
        for number, (columns, causes) in enumerate(entries, 1)
    ]

    # --- 6. Collect the facts per step
    steps = []
    for step in plan.steps:
        step_number = step_numbers[step.step_id]
        status = result_statuses[step.step_id]
        step_status = statuses_by_step.get(step.step_id)
        error_line = None
        if status == 'failed' and step_status is not None:
            error_line = find_error_line(step_status.error_details)
        steps.append(
            ResultStepFacts(
                step_id=step.step_id,
                step_number=step_number,
                step_title=titles_by_number.get(step_number)
                or write_step_title(step, source_names_by_step[step.step_id]),
                strategy=step.strategy,
                source_name=source_names_by_step[step.step_id],
                status=status,
                error_line=error_line,
                failed_dependencies=failed_dependencies_by_step[step.step_id],
                input_columns=step.source_columns,
                # in the order of the step's target columns
                columns_filled=sorted(
                    fills_by_step[step.step_id],
                    key=lambda fill: step.target_columns.index(fill.column),
                ),
            )
        )

    # --- 7. Write the first line from the totals
    recovery_stats = run_stats['recovery_stats']
    missing_total = recovery_stats['missing_cells_before']
    filled_total = recovery_stats['recovered_cells_count']
    left_empty_total = recovery_stats['missing_cells_after']
    missing_text = format_count(missing_total) + (
        ' missing value' if missing_total == 1 else ' missing values'
    )
    if missing_total == 0:
        first_line = 'Your dataset has no missing values'
    elif filled_total == 0:
        first_line = f"I couldn't fill any of your {missing_text}"
    elif left_empty_total == 0:
        first_line = f'I filled all of your {missing_text}'
    else:
        stay = 'stays' if left_empty_total == 1 else 'stay'
        first_line = (
            f'I filled {format_count(filled_total)} of your {missing_text}. '
            f'{format_count(left_empty_total)} {stay} empty'
        )
    # why values stay empty, when a step failed
    failed_numbers = [
        str(result_step.step_number)
        for result_step in steps
        if result_step.status == 'failed'
    ]
    skipped_count = sum(
        1 for result_step in steps if result_step.status == 'skipped'
    )
    if failed_numbers and left_empty_total > 0:
        step_word = 'step' if len(failed_numbers) == 1 else 'steps'
        first_line += (
            f', because {step_word} {join_words(failed_numbers)} failed'
        )
        pronoun = 'it' if len(failed_numbers) == 1 else 'them'
        if skipped_count == 1:
            first_line += f" and the step after {pronoun} couldn't run"
        elif skipped_count > 1:
            first_line += (
                f" and the {skipped_count} steps after {pronoun} couldn't run"
            )
    first_line += '.'

    facts = ResultFacts(
        missing_total=missing_total,
        filled_total=filled_total,
        left_empty_total=left_empty_total,
        first_line=first_line,
        steps=steps,
        left_empty=left_empty,
    )
    return facts


def quote_column_names(text: str, column_names: Sequence[str]) -> str:
    """Put every bare column name in a text in backticks.

    Args:
        text: A sentence, e.g. "Every row is missing cost_basis.".
        column_names: The dataset's column names.

    Returns:
        The text with each column name not yet in backticks put in them,
        e.g. "Every row is missing `cost_basis`.".
    """
    if not column_names:
        return text
    # longest first, so "unit_price_usd" wins over "unit_price"
    names = sorted(column_names, key=len, reverse=True)
    # a column name that is a whole word and not already in backticks
    pattern = re.compile(
        r'(?<![`\w])('
        + '|'.join(re.escape(name) for name in names)
        + r')(?![`\w])'
    )
    quoted_text = pattern.sub(r'`\1`', text)
    return quoted_text


def write_step_line(step: ResultStepFacts, problems: dict[str, str]) -> str:
    """Write a step's one line under What I filled.

    Args:
        step: The step's result facts.
        problems: The plain-words problem of each failed step, by step id,
            for the steps the summary LLM wrote one for.

    Returns:
        The line as markdown, e.g. "- **Step 1 · Match `orders.csv` to fill
        `city`** · 800 missing values filled".
    """
    title = (
        f'Step {step.step_number} · {step.step_title}{STATUS_TAGS[step.status]}'
    )
    if step.status == 'failed':
        ending = problems.get(step.step_id, 'This step failed.')
    elif step.status == 'skipped':
        numbers = [str(number) for number in step.failed_dependencies]
        step_word = 'step' if len(numbers) == 1 else 'steps'
        ending = f'needs {step_word} {join_words(numbers)}'
    elif not step.columns_filled:
        ending = 'no missing values filled'
    elif len(step.columns_filled) == 1:
        filled = step.columns_filled[0].filled
        value_word = 'value' if filled == 1 else 'values'
        ending = f'{format_count(filled)} missing {value_word} filled'
    else:
        fills = join_words(
            [
                f'{format_count(fill.filled)} `{fill.column}`'
                for fill in step.columns_filled
            ]
        )
        ending = f'{fills} values filled'
    shared_numbers = sorted(
        {
            number
            for fill in step.columns_filled
            for number in fill.shared_with_steps
        }
    )
    if shared_numbers:
        step_word = 'step' if len(shared_numbers) == 1 else 'steps'
        numbers_text = join_words([str(number) for number in shared_numbers])
        ending += f', together with {step_word} {numbers_text}'
    step_line = f'- **{title}** · {ending}'
    return step_line


def write_left_empty_reason(
    entry: ResultLeftEmpty,
    steps_by_number: dict[int, ResultStepFacts],
    no_step_reasons: dict[str, str],
    column_names: Sequence[str],
) -> str:
    """Write why the values of a left-empty entry stay empty.

    Args:
        entry: The left-empty entry.
        steps_by_number: The steps' result facts, by step number.
        no_step_reasons: The plain-words reason why no step fills a column,
            by left-empty id, for the entries the summary LLM wrote one for.
        column_names: The dataset's column names, put in backticks where
            they appear bare in the reason why no step fills a column.

    Returns:
        One sentence per cause; one cause for the whole entry has no count,
        e.g. "`cost_basis` is empty in these rows, so the formula has
        nothing to work with."
    """
    sentences = []
    for cause in entry.causes:
        if cause.cause == 'no step fills the column':
            no_step_reason = (
                no_step_reasons.get(entry.left_empty_id)
                or cause.reason
                or NO_LEFT_EMPTY_REASON
            )
            sentences.append(quote_column_names(no_step_reason, column_names))
            continue
        step = steps_by_number.get(cause.step_number or 0)
        web_limit = LIMITS_BY_CAUSE.get(cause.cause)
        inputs = (
            [f'`{column}`' for column in step.input_columns] if step else []
        )
        phrase = CAUSE_PHRASES[cause.cause].format(
            step=cause.step_number,
            limit=WEB_LIMIT_TEXTS[web_limit] if web_limit else '',
            source=f'`{step.source_name}`' if step else 'the source',
            inputs=join_words(inputs, 'or') or 'a value the formula needs',
        )
        # one cause for the whole entry stands alone as a sentence
        if cause.count == entry.count:
            sentence = phrase[0].upper() + phrase[1:] + '.'
        else:
            sentence = f'For {format_count(cause.count)} of them, {phrase}.'
        # the reason of a web limit is always given in the agreed words
        if web_limit and cause.reason:
            sentence += f' {cause.reason}'
        sentences.append(sentence)
    reason = ' '.join(sentences)
    return reason


def build_result_summary_md(
    facts: ResultFacts,
    column_names: Sequence[str],
    problems: dict[str, str],
    no_step_reasons: dict[str, str],
) -> str:
    """Write the result summary from the facts.

    Code writes every line. The summary LLM's lines, when given, replace the
    error of a failed step and the planner's reason for a column no step
    fills.

    Args:
        facts: The result facts.
        column_names: The dataset's column names, put in backticks where
            they appear bare in the LLM's lines and the planner's reasons.
        problems: The plain-words problem of each failed step, by step id.
        no_step_reasons: The plain-words reason why no step fills a column,
            by left-empty id.

    Returns:
        The summary as markdown, e.g.
            **I filled 100 of your 150 missing values. 50 stay empty.**

            ## What I filled

            - **Step 1 · Look up `ceo_name` on the web** · 100 missing
              values filled

            ## Left empty · 50 values

            - **`ceo_name` · 50**\\
              Step 1 reached its limit of 100 web requests. I send at most
              100 web requests per step, to keep Solantis free.
    """
    lines = [f'**{facts.first_line}**']
    if facts.steps:
        quoted_problems = {
            step_id: quote_column_names(problem, column_names)
            for step_id, problem in problems.items()
        }
        lines += ['', '## What I filled', '']
        lines += [
            write_step_line(step, quoted_problems) for step in facts.steps
        ]
    if facts.left_empty:
        values_word = 'value' if facts.left_empty_total == 1 else 'values'
        lines += [
            '',
            f'## Left empty · {format_count(facts.left_empty_total)} '
            f'{values_word}',
            '',
        ]
        steps_by_number = {step.step_number: step for step in facts.steps}
        for entry in facts.left_empty:
            columns = ', '.join(f'`{column}`' for column in entry.columns)
            reason = write_left_empty_reason(
                entry, steps_by_number, no_step_reasons, column_names
            )
            # a backslash at the end of the line breaks it, so the reason
            # shows under the title
            lines.append(
                f'- **{columns} · {format_count(entry.count)}**\\\n  {reason}'
            )
    summary_md = '\n'.join(lines) + '\n'
    return summary_md
