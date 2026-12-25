"""Translator nodes: the plan review and the result summary the user reads."""

import json
import logging
import time
from typing import Any, cast

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded
from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from solantis_mvp.redis.run_events import add_run_event
from solantis_mvp.worker.config import settings
from solantis_mvp.worker.constants import NO_LEFT_EMPTY_REASON
from solantis_mvp.worker.helpers.cost_and_runtime import (
    format_cost,
    measure_node_runtime,
    record_llm_call,
)
from solantis_mvp.worker.helpers.llm_config import (
    get_summary_llm,
    get_translator_llm,
)
from solantis_mvp.worker.helpers.output_data import (
    SOLANTIS_COLS,
    build_run_stats,
)
from solantis_mvp.worker.helpers.plan_review import (
    build_column_fills,
    build_plan_facts,
    build_result_facts,
    build_result_summary_md,
    replace_source_handles,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.helpers.run_records import save_run_record
from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    GraphError,
    PipelineBuilderState,
)
from solantis_mvp.worker.schemas.user_plan import (
    ResultSummaryDraft,
    ResultTextFacts,
    UserPlan,
    UserPlanDraft,
    UserPlanLeftEmpty,
    UserPlanSource,
    UserPlanStep,
)

log = logging.getLogger('solantis.graph')

# the first call plus one retry when the draft fails its checks
MAX_DRAFT_ATTEMPTS = 2


@measure_node_runtime('plan_translator')
def plan_translator(state: PipelineBuilderState) -> dict:
    """Translate the pending plan into the user-facing plan.

    Reads: pending_plan, missing_value_report, sources_metadata
    Writes: user_plan

    Args:
        state: Current PipelineBuilderState.

    Returns:
        {'user_plan': UserPlan}, or {'error': GraphError} when the LLM call
        fails or its answer does not match the schema after the retry.
    """
    if state.pending_plan is None or state.missing_value_report is None:
        raise ValueError('pending_plan and missing_value_report required')
    plan = state.pending_plan
    sources_metadata = state.sources_metadata or []
    add_run_event(state.run_id, 'plan_translating', 'plan_translator', {})

    # --- 1. Build the context pieces the LLM gets: the plan facts and the
    # plan
    # the counts, names and reasons per step, column and source that the
    # plan does not state itself
    facts = build_plan_facts(plan, state.missing_value_report, sources_metadata)
    # the plan as JSON, without the dataset paths of its steps, which are
    # system paths with nothing for the user, and without their not_filled,
    # whose counts and causes the plan facts give
    plan_json = plan.model_dump_json(
        indent=2,
        exclude={
            'steps': {
                '__all__': {
                    'input_dataset_uri',
                    'output_dataset_uri',
                    'not_filled',
                }
            }
        },
    )
    # the same plan naming each source as the user knows it, e.g.
    # "supplier_catalog.csv" instead of its handle
    plan_json = replace_source_handles(plan_json, sources_metadata)

    # the prompt versions the settings select, e.g.
    # "v0_translator_plan_review_system"
    system_key = (
        f'v{settings.translator_plan_review_system_prompt_version}'
        '_translator_plan_review_system'
    )
    user_key = (
        f'v{settings.translator_plan_review_user_prompt_version}'
        '_translator_plan_review_user'
    )
    # the LLM input: the system prompt with the task and the rules, and the
    # user prompt with the plan and the plan facts
    messages = build_prompt_messages(
        prompt_ids=[system_key, user_key],
        values_by_prompt={
            user_key: {
                'plan_json': plan_json,
                'plan_facts_json': facts.model_dump_json(indent=2),
            }
        },
    )

    # --- 2. Get the user plan draft from the LLM, with one retry when it
    # does not match the schema or the plan facts
    llm = get_translator_llm().with_structured_output(
        UserPlanDraft, method='json_schema', include_raw=True
    )
    # True when the draft still fails its checks after the retry
    wording_may_be_off = False
    for attempt in range(1, MAX_DRAFT_ATTEMPTS + 1):
        call_started = time.monotonic()
        # a failing call ends the run with a planning failure, since the
        # user never sees the plan written for the engineer instead; the
        # client already retried it 3 times, so this is the 4th failure
        try:
            # with include_raw=True the reply is always a dict with the keys
            # raw, parsed and parsing_error
            output = cast(dict[str, Any], llm.invoke(messages))
        # the graph task's time limit ends the run as stopped, not as a failure
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:
            log.exception('⚠️ [plan_translator] LLM call failed')
            return {
                'error': GraphError(
                    error_type='planning_failure',
                    source_node='plan_translator',
                    reason=f'plan_translator LLM call failed: {exc}',
                )
            }
        call_seconds = time.monotonic() - call_started
        response = output['raw']
        # add the call to the run's cost table and log its duration and
        # tokens
        if response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call(
                'plan_translator', model, response.usage_metadata
            )
            log.info(
                '🗣️ [plan_translator] attempt=%d model=%s seconds=%.1f usage=%s '
                'cost=%s',
                attempt,
                model,
                call_seconds,
                json.dumps(response.usage_metadata, default=str, indent=None),
                format_cost(cost),
            )
        # the error when the answer did not match the schema; such an answer
        # has no draft, so it is retried once and then ends the run with a
        # planning failure
        parsing_error = output['parsing_error']
        if parsing_error is not None:
            if attempt == MAX_DRAFT_ATTEMPTS:
                log.error(
                    '⚠️ [plan_translator] answer still does not match the '
                    'schema '
                    'after the retry: %s',
                    parsing_error,
                )
                return {
                    'error': GraphError(
                        error_type='planning_failure',
                        source_node='plan_translator',
                        reason=(
                            'plan_translator answer did not match the schema: '
                            f'{parsing_error}'
                        ),
                    )
                }
            log.warning(
                '⚠️ [plan_translator] answer does not match the schema: %s',
                parsing_error,
            )
            # retries left, so the LLM gets its own answer back with the error
            # and writes the whole draft again
            messages = [
                *messages,
                response,
                HumanMessage(
                    content=(
                        'Your answer does not match the schema. '
                        f'{parsing_error} Write the whole draft again so it '
                        'matches the schema.'
                    )
                ),
            ]
            continue
        # the parsed draft
        draft = output['parsed']

        # the plan facts go in as validation context, so the draft's
        # validator can compare its steps, sources and left-empty columns
        # with them
        try:
            draft = UserPlanDraft.model_validate(
                draft.model_dump(), context={'plan_facts': facts}
            )
            break
        except ValidationError as error:
            # the validator's message lists every problem, e.g.
            # "fill_steps needs exactly one entry for step_1, it has 0."
            problems = ' '.join(
                str(detail['msg']).removeprefix('Value error, ')
                for detail in error.errors()
            )
            if attempt == MAX_DRAFT_ATTEMPTS:
                # the draft is used as it is, its gaps filled from the plan
                # facts below, and the user plan carries a notice
                wording_may_be_off = True
                log.warning(
                    '⚠️ [plan_translator] draft still fails its checks after '
                    'the '
                    'retry: %s',
                    problems,
                )
                break
            log.warning(
                '⚠️ [plan_translator] draft fails its checks attempt=%d, '
                'retrying: '
                '%s',
                attempt,
                problems,
            )
            # the LLM gets its own answer back with the problems and writes
            # the whole draft again
            messages = [
                *messages,
                response,
                HumanMessage(
                    content=(
                        'Your draft does not match the plan facts. '
                        f'{problems} Write the whole draft again with these '
                        'problems fixed.'
                    )
                ),
            ]

    # --- 3. Merge the draft and the plan facts into the user plan
    # the plan facts decide which steps, sources and left-empty columns it
    # holds; the draft gives their text
    # step id -> the draft's text of the step
    step_drafts = {step.step_id: step for step in draft.fill_steps}
    # step id -> the plan step, for its confidence
    plan_steps = {step.step_id: step for step in plan.steps}
    # column -> values missing before any step, e.g. {"price": 5}
    missing_by_column = {
        column.column: column.missing for column in facts.columns
    }

    # steps, in plan order
    fill_steps = []
    for step_facts in facts.steps:
        step_draft = step_drafts.get(step_facts.step_id)
        # a step the draft misses gets a title from its columns, e.g. "Fill
        # `price` and `stock`", and empty texts the frontend hides
        column_names = [
            f'`{column.column}`' for column in step_facts.columns_filled
        ]
        fallback_title = 'Fill ' + (
            ', '.join(column_names[:-1]) + ' and ' + column_names[-1]
            if len(column_names) > 1
            else ''.join(column_names)
        )
        fill_steps.append(
            UserPlanStep(
                step_number=step_facts.step_number,
                step_title=(
                    step_draft.step_title if step_draft else fallback_title
                ),
                columns_filled=build_column_fills(
                    step_facts, missing_by_column
                ),
                rows_filled=step_draft.rows_filled if step_draft else None,
                step_rule=step_draft.step_rule if step_draft else '',
                step_strategy=step_draft.step_strategy if step_draft else '',
                waits_for_steps=step_facts.waits_for_steps,
                waits_for=step_draft.waits_for if step_draft else None,
                confidence=plan_steps[step_facts.step_id].expected_confidence,
            )
        )

    # sources, in the order of the plan facts; a source the draft misses
    # gets a sentence that only says whether it is used
    source_texts = {
        usage.source_name: usage.source_usage for usage in draft.source_usage
    }
    source_usage = []
    for source in facts.sources:
        # files are named as code, the target and the web in words
        label = (
            f'`{source.source_name}`'
            if source.kind == 'file'
            # capital first letter, e.g. "Your target dataset", "The web"
            else source.source_name[0].upper() + source.source_name[1:]
        )
        fallback_usage = (
            f'{label} is used.' if source.used else f'{label} is not used.'
        )
        source_usage.append(
            UserPlanSource(
                source_name=source.source_name,
                used=source.used,
                source_usage=source_texts.get(
                    source.source_name, fallback_usage
                ),
            )
        )

    # what stays empty, grouped by reason, so columns that share a reason are
    # shown together in one line under Left empty; each group's count is
    # the values left empty summed over its columns
    # column -> values left empty after all steps, from the plan facts
    left_empty_counts_in_facts = {
        entry.column: entry.count for entry in facts.left_empty
    }
    left_empty_reasons_in_facts = {}
    for entry in facts.left_empty:
        if entry.column_not_filled_reason:
            reason = entry.column_not_filled_reason
        elif entry.partial_fill_causes:
            reason = (
                'Most of these values stay empty because of '
                f'"{entry.partial_fill_causes[0].cause}".'
            )
        # neither, e.g. a forced plan step without a check, so the group gets
        # a neutral sentence as its explanation
        else:
            reason = NO_LEFT_EMPTY_REASON
        left_empty_reasons_in_facts[entry.column] = reason
    left_empty = []
    # columns already in a group, so a column a failed draft put in two
    # groups is counted once
    grouped_columns: set[str] = set()
    for group in draft.left_empty or []:
        # the group's columns that stay empty according to the plan facts and
        # are in no earlier group; a column the facts do not have is dropped
        columns = [
            column
            for column in group.columns
            if column in left_empty_counts_in_facts
            and column not in grouped_columns
        ]
        if not columns:
            continue
        grouped_columns.update(columns)
        left_empty.append(
            UserPlanLeftEmpty(
                columns=columns,
                count=sum(
                    left_empty_counts_in_facts[column] for column in columns
                ),
                explanation=group.explanation,
            )
        )
    # every column left empty that the draft put in no group gets its own
    # group, explained from the plan facts instead of the translator's text
    for column, count in left_empty_counts_in_facts.items():
        if column not in grouped_columns:
            left_empty.append(
                UserPlanLeftEmpty(
                    columns=[column],
                    count=count,
                    # taken from the plan facts, the reason why no step fills
                    # the column or the main cause of what steps leave empty
                    explanation=left_empty_reasons_in_facts[column],
                )
            )

    user_plan = UserPlan(
        summary=draft.summary,
        fill_strategy_summary=draft.fill_strategy_summary,
        fill_steps=fill_steps,
        target_understanding=draft.target_understanding,
        sources_provided=draft.sources_provided,
        source_usage=source_usage,
        notes=draft.notes,
        left_empty=left_empty or None,
        wording_may_be_off=wording_may_be_off,
    )
    # {EVAL_STORAGE_URI}/{user_id}/{run_id}/plan_shown.json in S3: the plan
    # in the words the user read, to compare with their reaction to it
    save_run_record(state.user_id, state.run_id, 'plan_shown.json', user_plan)
    return {'user_plan': user_plan}


@measure_node_runtime('result_translator')
def result_translator(state: FillGraphState) -> dict:
    """Write the result summary of the finished run.

    Code counts the facts from the scored dataset and the run's state, and
    writes the summary. The summary LLM is called only when a step failed
    or a column has no step, to put the error and the reason in everyday
    words. When its call fails, the summary keeps code's text, so the run
    never fails because of the summary.

    Args:
        state: The fill graph's state after the confidence scorer.

    Returns:
        {'text_summary_md': the summary as markdown}
    """
    if state.scoring_result is None or state.plan is None:
        raise ValueError(
            'scoring_result and plan are required for result_translator'
        )
    if state.missing_value_report is None:
        raise ValueError(
            'missing_value_report is required for result_translator '
            '(set by load_null_profiler)'
        )
    sources_metadata = state.sources_metadata or []

    # --- 1. Count the facts of the run; a run whose facts can't be counted
    # still finishes, without a summary
    try:
        scored_df = pl.read_parquet(state.scoring_result.scored_dataset_uri)
        run_stats = build_run_stats(
            full_df=scored_df, sources_metadata=sources_metadata
        )
        facts = build_result_facts(
            plan=state.plan,
            user_plan=state.user_plan,
            step_statuses=state.step_statuses,
            uncommitted_fills=state.uncommitted_fills,
            report=state.missing_value_report,
            scored_df=scored_df,
            run_stats=run_stats,
            sources_metadata=sources_metadata,
        )
        column_names = [
            column
            for column in scored_df.columns
            if column not in SOLANTIS_COLS
        ]
    # the graph task's time limit ends the run as stopped, not as a failure
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        log.exception(
            '🧾 [result_translator] ❌ result facts failed, no summary written'
        )
        return {'text_summary_md': None}

    # --- 2. Get the lines that need language from the LLM, only when there
    # are any; a line it leaves out or blank keeps code's text
    text_facts = ResultTextFacts(
        failed_steps=[step for step in facts.steps if step.status == 'failed'],
        no_step_columns=[
            entry
            for entry in facts.left_empty
            if any(
                cause.cause == 'no step fills the column'
                for cause in entry.causes
            )
        ],
    )
    problems: dict[str, str] = {}
    no_step_reasons: dict[str, str] = {}
    if text_facts.failed_steps or text_facts.no_step_columns:
        problems, no_step_reasons = write_result_texts(text_facts)

    # --- 3. Write the summary
    text_summary_md = build_result_summary_md(
        facts, column_names, problems, no_step_reasons
    )
    log.info('🧾 [result_translator] ✅ summary written')
    return {'text_summary_md': text_summary_md}


def write_result_texts(
    text_facts: ResultTextFacts,
) -> tuple[dict[str, str], dict[str, str]]:
    """Ask the summary LLM for the problem of each failed step and the
    reason of each column no step fills, in everyday words.

    Args:
        text_facts: The failed steps and the columns no step fills.

    Returns:
        The problems by step id and the reasons by left-empty id; both
        empty when the call fails.
    """
    problems: dict[str, str] = {}
    no_step_reasons: dict[str, str] = {}
    system_key = (
        f'v{settings.translator_result_summary_system_prompt_version}'
        '_translator_result_summary_system'
    )
    user_key = (
        f'v{settings.translator_result_summary_user_prompt_version}'
        '_translator_result_summary_user'
    )
    messages = build_prompt_messages(
        prompt_ids=[system_key, user_key],
        values_by_prompt={
            user_key: {
                # counts with thousands separators, e.g. "10,929"
                'result_facts_json': text_facts.model_dump_json(indent=2),
            }
        },
    )
    try:
        llm = get_summary_llm().with_structured_output(
            ResultSummaryDraft, method='json_schema', include_raw=True
        )
        call_started = time.monotonic()
        # with include_raw=True the reply is always a dict with the keys
        # raw, parsed and parsing_error
        output = cast(dict[str, Any], llm.invoke(messages))
        response = output['raw']
        if response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call('summary', model, response.usage_metadata)
            log.info(
                '🧾 [result_translator] model=%s seconds=%.1f cost=%s',
                model,
                time.monotonic() - call_started,
                format_cost(cost),
            )
        draft = output['parsed']
        if output['parsing_error'] is not None or draft is None:
            raise ValueError(
                f'answer does not match the schema: {output["parsing_error"]}'
            )
        failed_ids = {step.step_id for step in text_facts.failed_steps}
        no_step_ids = {
            entry.left_empty_id for entry in text_facts.no_step_columns
        }
        for step_draft in draft.failed_steps:
            if step_draft.step_id in failed_ids and step_draft.problem.strip():
                problems[step_draft.step_id] = step_draft.problem.strip()
        for entry_draft in draft.no_step_columns:
            if (
                entry_draft.left_empty_id in no_step_ids
                and entry_draft.reason.strip()
            ):
                no_step_reasons[entry_draft.left_empty_id] = (
                    entry_draft.reason.strip()
                )
    # the graph task's time limit ends the run as stopped, not as a failure
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        log.exception(
            "🧾 [result_translator] ❌ LLM call failed, keeping code's text"
        )
    return problems, no_step_reasons
