"""Planner node for the pipeline builder subgraph.

Explores the target and source datasets via tools, then emits the plan
as a terminal tool call.
"""

import contextvars
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal, NamedTuple, Optional, TypedDict, cast

import polars as pl
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AnyMessage,
    HumanMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.helpers.cost_and_runtime import (
    format_cost,
    measure_node_runtime,
    record_llm_call,
    record_unmeasured_call,
)
from solantis_mvp.worker.helpers.llm_config import get_planner_llm
from solantis_mvp.worker.helpers.llm_streaming import (
    mark_tools_for_streaming,
    stream_llm_reply,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    format_missing_value_summary,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.plan import (
    STEP_CHECK_TOOLS,
    EnrichedPlan,
    Plan,
    enrich_plan,
)
from solantis_mvp.worker.schemas.state import (
    GraphError,
    PipelineBuilderState,
    SourceMetadata,
)
from solantis_mvp.worker.tools.exploration_tools import (
    explore_missing_cells,
    explore_source_columns,
    explore_source_rows,
    explore_target_columns,
    explore_target_rows,
    explore_target_schema,
    find_web_sources,
    list_sources,
    open_url,
    query_with_sql,
)
from solantis_mvp.worker.tools.step_checks import (
    check_source_join_step,
    check_target_compute_step,
    check_target_lookup_step,
    check_web_lookup_step,
)

log = logging.getLogger('solantis.graph')


class PlannerOutput(TypedDict, total=False):
    """Partial state update returned by the planner node."""

    pending_plan: EnrichedPlan
    # the planner agent's conversation, ending with its plan
    planner_messages: list[AnyMessage]
    # the step check tool call results made in the run
    check_records: Optional[dict[str, list[dict]]]
    error: GraphError


# define max number of LLM calls allowed for the planner
MAX_ITERATIONS = 25

# the reply to a tool call whose arguments LangChain cannot read as JSON,
# e.g. {steps: 1} without quotes
INVALID_TOOL_CALL_MESSAGE = (
    "This call's arguments are not valid JSON, so it did not run. Call it "
    'again with valid arguments.'
)

# the planner's last turns, in which only the checks below or the plan run;
# the planner reads a turn's tool results in the next turn, so 3 leave it
# two turns to submit a valid plan
FINAL_TURNS = 3
FINAL_TURN_TOOLS = (
    # a source join step needs a passing check before it goes into the plan
    'check_source_join_step',
    # a target lookup step needs a passing check before it goes into the plan
    'check_target_lookup_step',
    # a web lookup step needs a passing check before it goes into the plan
    'check_web_lookup_step',
    # a target compute step needs a passing check before it goes into the
    # plan
    'check_target_compute_step',
)
FINAL_TURNS_MESSAGE = (
    'You have explored enough. Build the plan from what you have learned '
    'and submit it now.'
)
# how many turns before the cap the planner is told how many are left
HEADS_UP_TURNS_LEFT = 5
# the most tool calls of one turn the planner agent loop runs at the same
# time, each in its own thread; further calls wait for a free thread
MAX_PARALLEL_TOOL_CALLS = 8
# the most calls of each limited tool per planner run, counted per the
# values of its counted_per arguments, e.g. explore_target_columns once per
# set of columns; each call costs a planner turn, so a limit gives enough
# to decide.
# The planner system prompt states these limits as "at most" counts
TOOL_CALL_LIMITS: dict[str, dict] = {
    'explore_target_schema': {
        'limit': 1,
        'counted_per': (),
        'message': 'You already have the result of explore_target_schema.',
    },
    'list_sources': {
        'limit': 1,
        'counted_per': (),
        'message': 'You already have the result of list_sources.',
    },
    'explore_target_columns': {
        'limit': 1,
        'counted_per': ('columns',),
        'message': 'You already have the statistics of these columns.',
    },
    'explore_source_columns': {
        'limit': 1,
        'counted_per': ('source_handle', 'columns'),
        'message': (
            'You already have the statistics of these columns of '
            '{source_handle}.'
        ),
    },
    'explore_target_rows': {
        'limit': 2,
        'counted_per': ('columns',),
        'message': (
            'You have seen enough rows of the target. To see specific rows, '
            'use `query_with_sql`.'
        ),
        # added to the reply of the call that uses up the limit
        'last_call_notice': (
            'This was your last `explore_target_rows` call for these '
            'columns. To see specific rows, use `query_with_sql`.'
        ),
    },
    # the same columns always return the same counts and spans, only the
    # sample rows differ, so it runs once per columns and mode
    'explore_missing_cells': {
        'limit': 1,
        'counted_per': ('columns', 'missing'),
        'message': 'You already have the missing cells of these columns.',
    },
    # the same query always returns the same result, so it runs once
    'query_with_sql': {
        'limit': 1,
        'counted_per': ('sql',),
        'message': 'You already have the result of this query.',
    },
    'explore_source_rows': {
        'limit': 2,
        'counted_per': ('source_handle', 'columns'),
        'message': (
            'You have seen enough rows of {source_handle}. To see specific '
            'rows, use `query_with_sql`.'
        ),
        'last_call_notice': (
            'This was your last `explore_source_rows` call for these columns '
            'of {source_handle}. To see specific rows, use `query_with_sql`.'
        ),
    },
    # each call puts up to 10,000 characters of a page into the planner's
    # context, resent on every later turn
    # NOTE: might need to be raised if there is evidence the planner must
    # open more to get the information it needs
    'open_url': {
        'limit': 2,
        'counted_per': (),
        'message': (
            'You have opened the most pages this run allows, so you cannot '
            'open more. To test whether a page, an API or a search gives the '
            'missing values, write a web lookup step for it and check it '
            'with `check_web_lookup_step`, which reads the pages itself. To '
            'find other candidate sources, use `find_web_sources`.'
        ),
        'last_call_notice': 'This was your last `open_url` call in this run.',
    },
}

# tools the planner explores the data with
EXPLORATION_TOOLS = [
    explore_target_schema,
    explore_target_rows,
    explore_target_columns,
    explore_missing_cells,
    check_source_join_step,
    check_target_lookup_step,
    check_web_lookup_step,
    check_target_compute_step,
    query_with_sql,
    list_sources,
    explore_source_rows,
    explore_source_columns,
    find_web_sources,
    open_url,
]


def _build_sources_summary(sources_metadata: list[SourceMetadata]) -> str:
    """Build a concise text summary of available sources for the prompt.

    Args:
        sources_metadata: List of SourceMetadata entries from state,
            including the target and all external sources.

    Returns:
        Formatted string with one entry per external source showing
        handle, description, and column names. Inserted into the
        {sources_summary} placeholder in the user prompt.
    """
    entries = []
    # construct summary only for external sources, not the target itself
    for source in sources_metadata:
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        # get LLM friendly handle or fallback to original handle
        handle = source.semantic_handle or source.source_handle
        parts = [f'- handle: {handle}']
        if source.description:
            parts.append(f'  description: {source.description}')
        if source.schema_info:
            column_names = source.schema_info.get('column_names', [])
            if column_names:
                parts.append(f'  columns: {", ".join(column_names)}')
        entries.append('\n'.join(parts))
    return '\n'.join(entries) if entries else 'No source datasets available.'


def _build_messages(
    mode: Literal['initial', 'fix'],
    state: PipelineBuilderState,
    sources_summary: str,
) -> list:
    """Load and format the planner prompts.

    Args:
        mode: Planning mode — 'initial' for first-time planning,
            'fix' for revising after reviewer feedback.
        state: Current PipelineBuilderState with dataset context.
        sources_summary: Pre-built text summary of available sources.

    Returns:
        List of LangChain BaseMessage objects (system + user) with
        all placeholders substituted, ready for LLM invocation.
    """
    system_prompt_version = settings.planner_system_prompt_version
    system_key = f'v{system_prompt_version}_planner_system'

    if mode == 'fix':
        fix_prompt_version = settings.planner_initial_fix_user_prompt_version
        user_key = f'v{fix_prompt_version}_planner_initial_fix_user'
        prompt_ids = [system_key, user_key]
        # pass values from state to insert into the prompt
        values_by_prompt = {
            user_key: {
                'sample_json': state.sample_json or '',
                'null_report': (
                    state.missing_value_report.model_dump_json(indent=2)
                    if state.missing_value_report
                    else ''
                ),
                'dataset_profile': (
                    state.dataset_profile.model_dump_json(indent=2)
                    if state.dataset_profile
                    else ''
                ),
                'sources_summary': sources_summary,
                'user_context': state.user_context or 'None provided.',
                'failed_plan': (
                    state.pending_plan.model_dump_json(indent=2)
                    if state.pending_plan
                    else ''
                ),
                'plan_review_feedback': '\n'.join(
                    state.plan_review_feedback or []
                ),
            },
        }
    else:
        # mode == 'initial': first-time planning
        initial_prompt_version = settings.planner_initial_user_prompt_version
        user_key = f'v{initial_prompt_version}_planner_initial_user'
        prompt_ids = [system_key, user_key]
        values_by_prompt = {
            user_key: {
                'sample_json': state.sample_json or '',
                # pass the missing value report as a markdown summary table
                'null_report': (
                    format_missing_value_summary(state.missing_value_report)
                    if state.missing_value_report
                    else ''
                ),
                'dataset_profile': (
                    state.dataset_profile.model_dump_json(indent=2)
                    if state.dataset_profile
                    else ''
                ),
                'sources_summary': sources_summary,
                'user_context': state.user_context or 'None provided.',
            },
        }
    # returns a list of langchain message objects, ready to be passed to the LLM
    return build_prompt_messages(prompt_ids, values_by_prompt)


def _name_error_location(
    location: tuple[int | str, ...], plan_args: dict
) -> str:
    """Name where in the plan a validation error is, by step id.

    Args:
        location: The path to the invalid value, field names and list
            positions from the top of the plan, e.g. ("steps", 2,
            "web_lookup").
        plan_args: The plan the planner submitted, as tool-call args.

    Returns:
        The path joined with dots, with a step's position replaced by
        its step_id, e.g. "step_3.web_lookup". A plan-level path stays as
        it is, e.g. "missing_value_summary", and an error on the whole
        plan, whose path is empty, is named "plan".
    """
    if not location:
        return 'plan'
    location_parts = [str(part) for part in location]

    # an error inside a step starts with "steps" and the step's position,
    # e.g. ("steps", 2, "web_lookup"); any other error is a plan field
    step_position = location[1] if len(location) >= 2 else None
    if location[0] != 'steps' or not isinstance(step_position, int):
        return '.'.join(location_parts)

    # the step at that position in the plan the planner submitted
    submitted_steps = plan_args.get('steps') or []
    if step_position >= len(submitted_steps):
        return '.'.join(location_parts)
    step = submitted_steps[step_position]
    step_id = step.get('step_id') if isinstance(step, dict) else None

    # replace "steps.2" with the step's id, e.g. "step_3.web_lookup"
    if step_id:
        location_parts = [str(step_id), *location_parts[2:]]
    return '.'.join(location_parts)


def _format_plan_errors(
    validation_error: ValidationError, plan_args: dict
) -> str:
    """Write a rejected plan's validation errors as a reply to the planner.

    Args:
        validation_error: The error raised when building the plan from
            the planner's plan tool call.
        plan_args: The plan the planner submitted, as tool-call args.

    Returns:
        One line per error with where it is and what is wrong, then what
        to do next. Example:
            Your plan was not accepted because it breaks these rules:
            - step_3: web_lookup.extract_instructions holds one
              instruction per target column, ...

            Fix only what these errors name and keep the rest of the plan
            unchanged. If a fix changes a step, check the step again with
            its check tool. After the fixes, check that every other step
            still works with them, especially steps that depend on a
            fixed step. Then submit the whole plan again.
    """
    error_lines = []
    for error in validation_error.errors():
        location = _name_error_location(error['loc'], plan_args)
        # drop the label pydantic puts before errors our validators raise
        message = error['msg'].removeprefix('Value error, ')
        error_lines.append(f'- {location}: {message}')
    return (
        'Your plan was not accepted because it breaks these rules:\n'
        + '\n'.join(error_lines)
        + '\n\nFix only what these errors name and keep the rest of the '
        'plan unchanged. If a fix changes a step, check the step again '
        'with its check tool. After the fixes, check that every other '
        'step still works with them, especially steps that depend on a '
        'fixed step. Then submit the whole plan again.'
    )


def _check_call_limit(
    tool_call: ToolCall, call_counts: dict[tuple, int]
) -> tuple[str | None, str | None]:
    """Count a call of a limited tool, or stop it when over the limit.

    Args:
        tool_call: The planner's tool call, with its `name` and `args`,
            e.g. {"name": "explore_target_columns", "args": {"columns":
            ["city"]}, "id": "call_3"}.
        call_counts: How often each limited tool ran so far this run, one
            counter per tool and counted_per argument values, e.g.
            {("explore_target_columns", (("city",),)): 1}; the call is
            counted here when it may run.

    Returns:
        Two values:
        - The message the planner gets instead of the tool's result when
          the call is over its tool's limit, e.g. "You already have the
          statistics of column city."; None when the call may run because
          its tool has no limit or is within it.
        - The notice added to the tool's result when this call uses up
          the limit, e.g. "This was your last `open_url` call in this
          run."; None for every other call, and always None for a tool
          whose entry in TOOL_CALL_LIMITS has no last_call_notice.
    """
    call_limit = TOOL_CALL_LIMITS.get(tool_call['name'])
    # a tool not in TOOL_CALL_LIMITS, e.g. a check tool or find_web_sources,
    # may run any number of times, so it is never stopped or counted and
    # gets no notice
    if call_limit is None:
        return None, None

    if not call_limit['counted_per']:
        # a tool counted per run: one counter for all its calls
        count_key: tuple[str, tuple] = (tool_call['name'], ())
    else:
        # a tool counted per arguments: one counter for each distinct
        # combination of their values, e.g. ("companies", "country") for
        # column country of source companies
        argument_values = (
            tool_call['args'].get(argument)
            for argument in call_limit['counted_per']
        )
        # a list argument such as columns is a set of values: the same
        # columns in another order ask for the same thing, so they share a
        # counter. Sorted into a tuple, ["zip", "state"] = ["state", "zip"]
        counted_args = tuple(
            tuple(sorted(value)) if isinstance(value, list) else value
            for value in argument_values
        )
        count_key = (tool_call['name'], counted_args)

    if call_counts.get(count_key, 0) >= call_limit['limit']:
        # fill the message's placeholders from the call's arguments
        return call_limit['message'].format(**tool_call['args']), None
    # the call may run: add it to its counter, starting at 0
    call_counts[count_key] = call_counts.get(count_key, 0) + 1
    # the call that brings its counter to the limit is the last one
    # allowed, e.g. the second open_url call, so its result gets the
    # tool's notice; a tool without a last_call_notice gets none
    is_last_call = call_counts[count_key] == call_limit['limit']
    notice = call_limit.get('last_call_notice')
    if is_last_call and notice:
        # fill the notice's placeholders from the call's arguments
        return None, notice.format(**tool_call['args'])
    return None, None


class RunnableToolCall(NamedTuple):
    """A tool call of the planner agent that is within its tool's limit and
    runs this turn, with everything needed to run it."""

    # the agent's call, e.g. {"name": "list_sources", "args": {}, "id":
    # "call_3"}
    tool_call: ToolCall
    # the tool the call names
    tool_fn: BaseTool
    # the call's arguments merged with the injected arguments and the plan
    # context
    tool_args: dict
    # the notice added to the reply when this call uses up its tool's
    # limit, or None
    last_call_notice: str | None


def _run_tool_call(
    tool_call: ToolCall,
    tool_fn: BaseTool,
    tool_args: dict,
    last_call_notice: str | None,
) -> str:
    """Run one tool call of the planner agent loop and return its reply.

    Args:
        tool_call: The agent's tool call, e.g. {"name": "list_sources",
            "args": {}, "id": "call_3"}.
        tool_fn: The tool the call names.
        tool_args: The call's arguments merged with the injected
            arguments and the plan context.
        last_call_notice: The notice added to the reply when this call
            uses up its tool's limit, e.g. "This was your last `open_url`
            call in this run.", or None.

    Returns:
        The tool's reply, with the notice added at the end when one is
        given.
    """
    result = tool_fn.invoke(tool_args)
    # append the tool's last call notice to the tool call result
    if last_call_notice:
        result = f'{result}\n\n{last_call_notice}'
    if tool_call['name'] in STEP_CHECK_TOOLS.values():
        # every step check with what the planner saw, so a run's evidence
        # for each step can be read back from the logs
        log.info(
            '🔎 [planner] step check tool=%s args=%s reply=%s',
            tool_call['name'],
            json.dumps(tool_call['args'], default=str),
            result,
        )
    return result


# define loop that runs the planner agent, driven by the parameters passed
# and returning the plan
def _run_planner_agent_loop(
    llm: BaseChatModel,
    tools: list,
    messages: list,
    injected_args: dict,
    plan_class: type[Plan],
    *,
    plan_context: dict | None = None,
    max_iterations: int = MAX_ITERATIONS,
    cost_label: str = 'planner',
) -> Plan | None:
    """Run the planner's tool-calling loop.

    Binds `tools + [plan_class]` to the LLM so the LLM can either call
    exploration tools or emit `plan_class` as a terminal tool call.
    Each tool call's args are merged with `injected_args` — tools
    ignore args they don't declare via InjectedToolArg.

    Args:
        llm: Base LLM instance (this helper binds the tools).
        tools: Exploration tool objects.
        messages: Initial conversation; mutated in place as the loop
            appends LLM responses and tool messages.
        injected_args: Merged into every tool call. Tools ignore args
            they don't declare via InjectedToolArg.
        plan_class: The plan schema bound as a terminal tool. Its
            class name is detected to end the loop.
        plan_context: The dataset's columns and its columns with missing
            values, which the submitted plan's steps are checked against,
            e.g. {"dataset_columns": ["name", "city"],
            "columns_with_missing_values": ["city"]}; None skips the check.
        max_iterations: Hard cap on LLM calls; on exhaustion, falls
            back to a single forced `with_structured_output` call.
        cost_label: The label of the cost table row the loop's LLM calls
            belong to, e.g. "planner", or "feedback_evaluator" for the
            subagent that runs on this loop.

    Returns:
        The plan, or None if the LLM stopped without calling any tools
        before emitting a plan.
    """
    # the LLM emits the plan as a tool call with the schema's class
    # name — detect it by name to know when to break out of the loop
    plan_tool_name = plan_class.__name__
    # name → tool object so we can dispatch tool calls in the loop
    tool_map = {tool.name: tool for tool in tools}

    # bind exploration tools + plan_class (the structured output schema
    # the LLM emits as a terminal tool call). cache_control caches the
    # stable prefix so only new messages cost full tokens per iteration.
    planner_tools = tools + [plan_class]
    # for an Anthropic client each tool becomes an Anthropic tool description
    # marked to stream its calls' arguments. Other LLMs get the tools as they
    # are
    bound_tools = (
        mark_tools_for_streaming(planner_tools)
        if isinstance(llm, ChatAnthropic)
        else planner_tools
    )
    llm_with_tools = llm.bind_tools(bound_tools).bind(
        cache_control={'type': 'ephemeral'},
    )

    iteration = 0
    # calls of limited tools so far this run, one counter per tool and
    # counted_per argument values, e.g. {('open_url', ()): 2,
    # ('explore_target_columns', (('city',),)): 1}
    call_counts: dict[tuple, int] = {}
    while iteration < max_iterations:
        # ask the LLM for the next move (tool call or terminal plan), timed
        # for the log, e.g. how long writing the plan takes
        call_started = time.monotonic()
        # streamed, so a long reply such as a whole plan keeps the
        # connection busy and finishes; sent in one piece at the end, it
        # times out once writing it takes longer than the request timeout
        response = stream_llm_reply(llm_with_tools, messages)
        call_seconds = time.monotonic() - call_started
        messages.append(response)

        # log token usage, cost and duration from the LLM provider for this
        # iteration, and add the call to the run's cost table
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            # add this call's tokens and cost to the cost table row named by
            # cost_label, and keep this one call's cost for the log line
            cost = record_llm_call(
                node=cost_label, model=model, usage=response.usage_metadata
            )
            # one log line per LLM call in the worker log, tagged with the
            # cost label, e.g. "💰 [feedback_evaluator] iteration=0 ..."
            log.info(
                '💰 [%s] iteration=%d model=%s seconds=%.1f usage=%s cost=%s',
                cost_label,
                iteration,
                model,
                call_seconds,
                json.dumps(response.usage_metadata, default=str, indent=None),
                format_cost(cost),
            )

        # log the LLM's reasoning text (content blocks before tool calls)
        if isinstance(response.content, list):
            reasoning = ' '.join(
                block['text']
                for block in response.content
                if isinstance(block, dict) and block.get('type') == 'text'
            )
        else:
            reasoning = response.content
        if reasoning:
            log.warning('[planner] reasoning: %s', reasoning)

        # check whether the LLM emitted the terminal plan tool call
        plan_tool_call = next(
            (
                tool_call
                for tool_call in response.tool_calls
                if tool_call['name'] == plan_tool_name
            ),
            None,
        )
        plan_errors = ''
        if plan_tool_call:
            # construct the plan instance from the LLM's tool-call args
            # and return — loop is done. A plan that breaks a rule of the
            # plan model gets its errors as the tool call's reply instead
            try:
                return plan_class.model_validate(
                    plan_tool_call['args'], context=plan_context
                )
            except ValidationError as validation_error:
                plan_errors = _format_plan_errors(
                    validation_error, plan_tool_call['args']
                )
                log.warning('[planner] plan rejected: %s', plan_errors)

        # LangChain lists a tool call in invalid_tool_calls when it cannot
        # read its streamed arguments as JSON, even after closing brackets a
        # cut-off call left open; such a call does not run, the loop goes on
        for invalid_call in response.invalid_tool_calls:
            log.warning(
                '⚠️ [planner] invalid tool call name=%s error=%s',
                invalid_call.get('name'),
                invalid_call.get('error'),
            )
            # the planner agent gets, as the call's result, a message saying
            # the call did not run and asking for it again in full
            messages.append(
                ToolMessage(
                    content=INVALID_TOOL_CALL_MESSAGE,
                    tool_call_id=invalid_call['id'],
                )
            )

        # LLM stopped without calling any tools — cannot continue
        if not response.tool_calls and not response.invalid_tool_calls:
            log.warning(
                '[planner] LLM returned no tool calls at iteration=%d',
                iteration,
            )
            return None

        # the reply to each tool call of this turn, by the call's id, e.g.
        # {"call_1": "Columns of companies: ...", "call_2": "You already
        # have the result of list_sources."}
        replies: dict[str | None, str] = {}
        # the calls of this turn that run, in the order the agent made them,
        # e.g. [RunnableToolCall(tool_call={"name": "list_sources", "args":
        # {}, "id": "call_1"}, tool_fn=list_sources, tool_args={...},
        # last_call_notice=None)]
        runnable_calls: list[RunnableToolCall] = []

        # decide for each call in call order whether it runs, counting it
        # against its tool's limit
        for tool_call in response.tool_calls:
            tool_fn = tool_map.get(tool_call['name'])
            # the message replacing the result of a call over its tool's
            # limit, or of any call but a spot check in the last turns;
            # None for a call that may run
            if (
                iteration >= max_iterations - FINAL_TURNS
                and tool_call['name'] not in FINAL_TURN_TOOLS
            ):
                limit_message: str | None = FINAL_TURNS_MESSAGE
                last_call_notice: str | None = None
            # every call outside the last turns: block the call with its
            # tool's message when it is over the limit, and warn when it is
            # the last call the limit allows
            else:
                limit_message, last_call_notice = _check_call_limit(
                    tool_call, call_counts
                )
            log.warning(
                '[planner] calling tool=%s over_limit=%s args=%s',
                tool_call['name'],
                limit_message is not None,
                json.dumps(tool_call['args'], default=str),
            )
            if tool_call['name'] == plan_tool_name:
                # the rejected plan submission gets its validation errors
                replies[tool_call['id']] = plan_errors
            elif tool_fn is None:
                replies[tool_call['id']] = json.dumps(
                    {'error': f'Unknown tool: {tool_call["name"]}'}
                )
            elif limit_message is not None:
                # the call is over its tool's limit: the tool does not run
                replies[tool_call['id']] = limit_message
            else:
                # merge LLM-supplied args with node-injected args. Tools
                # ignore args they don't declare, so one dict serves them all
                merged_args = {
                    **tool_call['args'],
                    **injected_args,
                    'plan_context': plan_context,
                }
                # the call is within its tool's limit, so it runs below
                runnable_calls.append(
                    RunnableToolCall(
                        tool_call=tool_call,
                        tool_fn=tool_fn,
                        tool_args=merged_args,
                        last_call_notice=last_call_notice,
                    )
                )

        # the calls of every tool but the step checks, e.g. list_sources or
        # find_web_sources, which can run at the same time
        exploration_calls = [
            call
            for call in runnable_calls
            if call.tool_call['name'] not in STEP_CHECK_TOOLS.values()
        ]
        # the step check calls, which run one after another, since a check
        # reads the results of the checks run before it
        check_calls = [
            call
            for call in runnable_calls
            if call.tool_call['name'] in STEP_CHECK_TOOLS.values()
        ]

        # run the exploration calls at the same time, each in its own thread
        if exploration_calls:
            with ThreadPoolExecutor(
                max_workers=min(len(exploration_calls), MAX_PARALLEL_TOOL_CALLS)
            ) as pool:
                pending_replies = {
                    call.tool_call['id']: pool.submit(
                        # a new thread starts without this thread's context
                        # variables, so the call runs in a copy of them; it
                        # carries the run's cost table the tool records into
                        contextvars.copy_context().run,
                        _run_tool_call,
                        tool_call=call.tool_call,
                        tool_fn=call.tool_fn,
                        tool_args=call.tool_args,
                        last_call_notice=call.last_call_notice,
                    )
                    for call in exploration_calls
                }
            # collect each call's reply once all threads are done. When a
            # tool raised in its thread, result() raises the same error
            # here, and planning fails
            for call_id, pending_reply in pending_replies.items():
                replies[call_id] = pending_reply.result()

        # run the step checks in call order, after the exploration calls,
        # since each check reads the results of the checks run before it
        for call in check_calls:
            replies[call.tool_call['id']] = _run_tool_call(
                tool_call=call.tool_call,
                tool_fn=call.tool_fn,
                tool_args=call.tool_args,
                last_call_notice=call.last_call_notice,
            )

        # feed the replies back in the order the agent made the calls
        for tool_call in response.tool_calls:
            messages.append(
                ToolMessage(
                    content=replies[tool_call['id']],
                    tool_call_id=tool_call['id'],
                )
            )

        # tell the planner when only a few turns are left; the message joins
        # this turn's tool results as a text block of the same user turn
        if max_iterations - iteration - 1 == HEADS_UP_TURNS_LEFT:
            messages.append(
                HumanMessage(content=f'{HEADS_UP_TURNS_LEFT} turns left.')
            )

        iteration += 1

    # hit max_iterations without a terminal plan — force a structured
    # output as a last resort so the caller still gets a result back
    log.warning(
        '[planner] hit max_iterations=%d, forcing plan emission',
        max_iterations,
    )
    # TODO: measure structured output calls too; their cost is not in the
    # run's cost table yet, only counted as unmeasured
    record_unmeasured_call(node=cost_label)
    # TODO: validate the forced plan too; it skips every plan validator (web
    # lookup rules, step columns, passing checks, dependencies), so a broken
    # plan can reach the gate
    # TODO: stream the forced plan too; unstreamed, no bytes arrive until the
    # plan's last token is written, so a longer write times out, is sent 5
    # more times, then raises APITimeoutError and planning fails
    forced_llm = llm.with_structured_output(plan_class)
    forced_plan = cast(
        Plan,
        forced_llm.invoke(
            messages + [HumanMessage(content='Submit your plan now.')]
        ),
    )
    return forced_plan


def _plan(
    state: PipelineBuilderState,
    mode: Literal['initial', 'fix'],
) -> PlannerOutput:
    """Plan against the target dataset (initial or revision-after-feedback).

    Args:
        state: Current PipelineBuilderState. Requires `target_dataset_uri`.
        mode: 'initial' for first-time planning, 'fix' for revising
            after plan review feedback.

    Returns:
        {'pending_plan': EnrichedPlan} on success,
        {'error': GraphError} on failure.
    """
    # validate required state
    if not state.target_dataset_uri:
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='planner',
                reason='target_dataset_uri is not set on state',
            )
        }

    # build the conversation
    sources_metadata = state.sources_metadata or []
    sources_summary = _build_sources_summary(sources_metadata)
    messages = _build_messages(mode, state, sources_summary)

    # open the target lazily once; each tool call reads only what it needs
    target_lf = pl.scan_parquet(state.target_dataset_uri)

    # merged into every tool call; tools ignore args they don't declare
    injected_args = {
        'target_lf': target_lf,
        # the target's path, for tools that read it lazily (spot check)
        'target_uri': state.target_dataset_uri,
        # the target on S3, for the SQL tool that runs on the sandbox
        # worker, which can't read this worker's /tmp
        'target_s3_uri': state.target_s3_uri,
        'sources_metadata': sources_metadata,
    }

    # the dataset context for the plan validators: the target's columns,
    # the columns with missing values, e.g. ["ticker", "city"], and each
    # one's missing count from the report, e.g. {"ticker": 12, "city": 5}
    plan_context: Optional[dict[str, Any]] = (
        {
            'dataset_columns': target_lf.collect_schema().names(),
            'columns_with_missing_values': [
                column.name for column in state.missing_value_report.columns
            ],
            'missing_counts': {
                column.name: column.null_count
                for column in state.missing_value_report.columns
            },
            # results of tool calls the validators check the plan against,
            # keyed by tool name, filled while the planner explores
            'tool_call_results': {
                # one entry per call, oldest first, with its args, result
                # and column counts
                'check_source_join_step': [],
                'check_target_lookup_step': [],
                'check_web_lookup_step': [],
                'check_target_compute_step': [],
            },
        }
        if state.missing_value_report
        else None
    )

    try:
        # run the tool-calling loop until the LLM emits the plan
        plan = _run_planner_agent_loop(
            llm=get_planner_llm(),
            # pass the full set of exploration tools,
            # including the Plan structured output schema
            tools=EXPLORATION_TOOLS,
            messages=messages,
            injected_args=injected_args,
            plan_class=Plan,
            plan_context=plan_context,
        )

        if plan is None:
            return {
                'error': GraphError(
                    error_type='planning_failure',
                    source_node='planner',
                    reason=(
                        'LLM stopped without emitting a plan or calling tools'
                    ),
                )
            }

        # enrich each step with computed facts for what was left missing and
        # add dataset urls only used by downstream consumers of the plan
        enriched_plan = enrich_plan(plan, plan_context)
        # TODO: drop steps whose check shows they fill nothing, take them out
        # of other steps' depends_on and move their columns to
        # columns_not_filled. Without it, an unvalidated forced plan can
        # dispatch such a step, which fails its validation cell after paid
        # engineer retries and fails every step that waits for it

        log.info(
            '🧠 [planner] plan emitted: %d steps, mode=%s',
            len(enriched_plan.steps),
            mode,
        )
        # the full plan as JSON, so a run's log keeps what the planner wrote
        log.info('🧠 [planner] plan: %s', enriched_plan.model_dump_json())
        # the step check results go on state with the conversation, so a
        # plan revision keeps the passing checks of the steps it leaves
        # unchanged instead of checking them again
        check_records: Optional[dict[str, list[dict]]] = None
        if plan_context is not None:
            check_records = {}
            for tool_name, records in plan_context['tool_call_results'].items():
                check_records[tool_name] = []
                for record in records:
                    # the row ids as lists, which the checkpointer can store
                    filled_row_ids = {
                        column: row_ids.to_list()
                        for column, row_ids in record['filled_row_ids'].items()
                    }
                    check_records[tool_name].append(
                        {**record, 'filled_row_ids': filled_row_ids}
                    )
        return {
            'pending_plan': enriched_plan,
            'planner_messages': messages,
            'check_records': check_records,
        }

    except Exception as exc:
        log.exception('[planner] planning failed')
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='planner',
                reason=str(exc),
            )
        }


@measure_node_runtime('planner')
def planner(state: PipelineBuilderState) -> PlannerOutput:
    """Planner node: plan for the first time, or revise the plan after
    review feedback.

    Routing rules:
    - no review feedback: first-time planning via
      `_plan(mode='initial')`.
    - `plan_review_feedback` set: revise the prior plan based on reviewer
      feedback via `_plan(mode='fix')`.

    Args:
        state: Current PipelineBuilderState.

    Returns:
        {'pending_plan': EnrichedPlan} on success,
        {'error': GraphError} on failure.
    """
    # reviewer feedback revises the prior plan; otherwise plan from scratch
    # TODO: nothing sets plan_review_feedback yet; set from the user's
    # requested changes in #339
    mode: Literal['initial', 'fix'] = (
        'fix' if state.plan_review_feedback is not None else 'initial'
    )
    log.info('🧠 [planner] start mode=%s', mode)
    return _plan(state, mode=mode)
