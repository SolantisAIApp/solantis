"""The counts and names of a plan per step, column and source."""

import logging
import re
from typing import Optional

from solantis_mvp.worker.constants import (
    NO_LEFT_EMPTY_REASON,
    PUBLIC_WEB_HANDLE,
    TARGET_INTERNAL_HANDLE,
)
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import (
    WEB_LIMIT_CAUSES,
    EnrichedPlan,
    WebLimit,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.user_plan import (
    ColumnFacts,
    ColumnFill,
    LeftEmptyFacts,
    NotFilledCause,
    PlanFacts,
    SourceFacts,
    StepColumnFacts,
    StepFacts,
)

log = logging.getLogger('solantis.graph')

# the names the frontend shows for the target and the web
TARGET_SOURCE_NAME = 'your target dataset'
WEB_SOURCE_NAME = 'the web'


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
