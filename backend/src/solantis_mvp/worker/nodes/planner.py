"""Planner node for the imputation core subgraph.

Explores the target and source datasets via tools, then emits a
structured SampleImputationPlan as a terminal tool call.
"""

import json
import logging
from typing import Literal, TypedDict, cast

import polars as pl
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.messages.tool import ToolCall

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.llm_config import get_planner_llm
from solantis_mvp.worker.helpers.planner_tools import (
    explore_source_column,
    explore_source_rows,
    explore_target_column,
    explore_target_rows,
    explore_target_schema,
    list_sources,
    web_search,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.imputation_plan import SampleImputationPlan
from solantis_mvp.worker.schemas.state import (
    GraphError,
    ImputationCoreState,
    SourceMetadata,
)

log = logging.getLogger('horizon.graph')

PlanMode = Literal['initial', 'fix', 'full_dataset']


class PlannerOutput(TypedDict, total=False):
    """Partial state update returned by the planner node."""

    pending_plan: SampleImputationPlan
    error: GraphError


# define max number of LLM calls allowed for the planner
MAX_ITERATIONS = 25

# define all tools available to the planner
EXPLORATION_TOOLS = [
    explore_target_schema,
    explore_target_rows,
    explore_target_column,
    list_sources,
    explore_source_rows,
    explore_source_column,
    web_search,
]

# create map to match LLM referenced tool names to tool functions (objects)
TOOL_MAP = {tool.name: tool for tool in EXPLORATION_TOOLS}

# maps each tool to the InjectedToolArg names it expects;
# these are added by the node before invocation, the LLM does not see them
INJECTED_ARG_BY_TOOL = {
    'explore_target_schema': ('target_df',),
    'explore_target_rows': ('target_df',),
    'explore_target_column': ('target_df',),
    'list_sources': ('sources_metadata',),
    'explore_source_rows': ('sources_metadata',),
    'explore_source_column': ('sources_metadata',),
}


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
        if source.source_handle == 'target_internal':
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


def _detect_mode(state: ImputationCoreState) -> PlanMode:
    """Determine planning mode from state.

    Args:
        state: Current ImputationCoreState.

    Returns:
        One of 'fix', 'full_dataset', or 'initial':
        - 'fix': reviewer rejected the plan — revise based on
          feedback
        - 'full_dataset': approved sample plan exists — re-plan
          for full dataset
        - 'initial': first time planning for this sample
    """
    # if there is feedback from the plan reviewer, we need to revise the plan
    if state.plan_review_feedback is not None:
        return 'fix'
    # if there is a sample plan, we need to re-plan for the full dataset
    if state.sample_plan is not None:
        return 'full_dataset'
    # if none of the above are true, the default value is initial, and this is
    # the first time planning for this sample
    return 'initial'


def _build_messages(
    mode: PlanMode,
    state: ImputationCoreState,
    sources_summary: str,
) -> list:
    """Load and format prompt templates into LangChain messages.

    Args:
        mode: Planning mode ('initial', 'fix', or 'full_dataset').
        state: Current ImputationCoreState with dataset context.
        sources_summary: Pre-built text summary of available sources.

    Returns:
        List of LangChain BaseMessage objects (system + user) with
        all placeholders substituted, ready for LLM invocation.
    """
    system_prompt_version = settings.planner_system_prompt_version
    system_key = f'v{system_prompt_version}_planner_system'

    if mode == 'fix':
        fix_prompt_version = settings.planner_initial_fix_user_prompt_version
        user_key = f'v{fix_prompt_version}_planner_sample_initial_fix_user'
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
        # if mode is not fix, this is the intital plan for the sample dataset
        # TODO: a branch for full dataset replanning needs to be added above
        initial_prompt_version = settings.planner_initial_user_prompt_version
        user_key = f'v{initial_prompt_version}_planner_sample_initial_user'
        prompt_ids = [system_key, user_key]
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
            },
        }
    # returns a list of langchain message objects, ready to be passed to the LLM
    return build_prompt_messages(prompt_ids, values_by_prompt)


def _invoke_tool(
    tool_call: ToolCall,
    target_df: pl.DataFrame,
    sources_metadata: list[SourceMetadata],
) -> str:
    """Execute a single tool call, merging LLM-provided args with
    injected args that the LLM cannot see but the tool requires.

    Args:
        tool_call: Dict from the LLM response with 'name' and 'args'.
        target_df: In-memory target dataset
        sources_metadata: Source metadata list, containing in-memory source uris

    Returns:
        JSON string with the tool's output, to be wrapped in a
        ToolMessage and appended to the conversation.
    """
    tool_name = tool_call['name']
    tool_args = dict(tool_call['args'])

    # add injected arguments the LLM does not supply for the tool name
    # that was called
    injected_args = INJECTED_ARG_BY_TOOL.get(tool_name, ())
    if 'target_df' in injected_args:
        tool_args['target_df'] = target_df
    if 'sources_metadata' in injected_args:
        tool_args['sources_metadata'] = sources_metadata

    # invoke the tool to append to the messages for the LLM to see
    return TOOL_MAP[tool_name].invoke(tool_args)


def _strip_reserved_fields(
    plan: SampleImputationPlan,
    mode: PlanMode,
) -> None:
    """Reset "do not populate" fields to None in-place.

    In full_dataset mode, reuse_status and sample_plan_diff are
    expected to be populated by the LLM and are preserved. In
    initial/fix mode they are cleared.

    Args:
        plan: The SampleImputationPlan emitted by the LLM.
        mode: Planning mode ('initial', 'fix', or 'full_dataset').
    """
    for step in plan.steps:
        step.input_dataset_uri = None
        step.output_dataset_uri = None
        step.existing_notebook_uri = None
        if mode != 'full_dataset':
            step.reuse_status = None
    if mode != 'full_dataset':
        plan.sample_plan_diff = None


def planner(state: ImputationCoreState) -> PlannerOutput:
    """Planner node: explore datasets via tools, emit an SampleImputationPlan.

    The LLM is given exploration tools and the SampleImputationPlan schema as
    a terminal tool. It explores freely until it calls SampleImputationPlan,
    which ends the loop. If it hits the max iteration limit without emitting a
    plan, we force structured output as a fallback.

    Args:
        state: Current ImputationCoreState with dataset context,
            sources, and optional prior plan / reviewer feedback.

    Returns:
        Dict updating state — either {'pending_plan': SampleImputationPlan}
        on success, or {'error': GraphError} on failure.
    """
    # TODO(#359): full-dataset planning is not yet implemented — the
    # planner currently ignores sample_plan and re-plans from scratch.
    # Until mode-aware logic lands, short-circuit with a clear error
    # when invoked in the full-dataset graph.
    if state.graph_mode == 'full':
        log.warning(
            '\n'
            + '=' * 72
            + '\n'
            + '  ⚠️  PLANNER SHORT-CIRCUITED — FULL-DATASET MODE NOT '
            'YET IMPLEMENTED\n'
            + '=' * 72
            + '\n'
            + '  The full-dataset graph invoked the planner but mode-\n'
            + '  aware planning (consume sample_plan instead of re-\n'
            + '  planning from scratch) is scheduled for story #359.\n'
            + '  Returning a planning_failure error to unwind the run.\n'
            + '=' * 72,
        )
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='planner',
                reason=(
                    'full-dataset planning not yet implemented (#359) — '
                    'the planner does not currently consume sample_plan'
                ),
                attempts_made=0,
            )
        }

    # determine planning mode based on state fields
    mode = _detect_mode(state)
    log.info('[planner] mode=%s', mode)

    # --- prepare prompt context ---

    sources_metadata = state.sources_metadata or []
    sources_summary = _build_sources_summary(sources_metadata)
    messages = _build_messages(mode, state, sources_summary)

    # if the target dataset URL is not set, return an error
    if not state.target_dataset_uri:
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='planner',
                reason='target_dataset_uri is not set on state',
                attempts_made=0,
            )
        }

    # load target parquet into memory for tool injection
    target_df = pl.read_parquet(state.target_dataset_uri)

    # --- set up LLM with tools + SampleImputationPlan as terminal tool ---

    llm = get_planner_llm()
    # SampleImputationPlan is bound as a tool so the LLM can emit it as a
    # tool call; we detect it in the loop and treat it as the final output
    llm_with_tools = llm.bind_tools(
        EXPLORATION_TOOLS + [SampleImputationPlan]
    ).bind(
        # Anthropic prompt caching: caches the stable prefix across
        # iterations so only new messages are processed at full cost.
        # Cached content: system prompt, tool schemas, and the user
        # prompt (sample JSON, null report, dataset profile, sources
        # summary, user context, and in fix mode the failed plan +
        # reviewer feedback), plus prior conversation turns.
        cache_control={'type': 'ephemeral'},
    )

    iteration = 0
    plan: SampleImputationPlan | None = None
    try:
        # --- tool-calling loop ---
        # runs until the LLM emits SampleImputationPlan, stops calling tools,
        # or we hit MAX_ITERATIONS
        while iteration < MAX_ITERATIONS:
            response = llm_with_tools.invoke(messages)
            messages.append(response)

            # log usage data, provided by LangChain (ChatAnthropic in this case)
            if hasattr(response, 'usage_metadata') and response.usage_metadata:
                log.info(
                    '[planner] iteration=%d usage=%s',
                    iteration,
                    json.dumps(
                        response.usage_metadata, default=str, indent=None
                    ),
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

            # check if the LLM emitted the terminal SampleImputationPlan tool
            plan_tool_call = next(
                (
                    tool_call
                    for tool_call in response.tool_calls
                    if tool_call['name'] == 'SampleImputationPlan'
                ),
                None,
            )
            # if a SampleImputationPlan tool call was emitted, unpack the LLM's
            # args into an SampleImputationPlan object
            if plan_tool_call:
                plan = SampleImputationPlan(**plan_tool_call['args'])
                break

            # LLM stopped without calling any tools — cannot continue
            if not response.tool_calls:
                log.warning(
                    '[planner] LLM returned no tool calls at iteration=%d',
                    iteration,
                )
                break

            # execute each exploration tool call and feed results back
            for tool_call in response.tool_calls:
                # log each tool call name and full arguments
                log.warning(
                    '[planner] calling tool=%s args=%s',
                    tool_call['name'],
                    json.dumps(tool_call['args'], default=str),
                )

                result = _invoke_tool(tool_call, target_df, sources_metadata)
                messages.append(
                    ToolMessage(content=result, tool_call_id=tool_call['id'])
                )

            iteration += 1
        else:
            # while-else: ran out of iterations without the LLM emitting
            # a plan — force structured output as a last resort
            log.warning(
                '[planner] hit max_iterations=%d, forcing plan emission',
                MAX_ITERATIONS,
            )
            forced_llm = llm.with_structured_output(SampleImputationPlan)
            plan = cast(
                SampleImputationPlan,
                forced_llm.invoke(
                    messages + [HumanMessage(content='Submit your plan now.')]
                ),
            )

        if plan is None:
            return {
                'error': GraphError(
                    error_type='planning_failure',
                    source_node='planner',
                    reason=(
                        'LLM stopped without emitting a plan or calling tools'
                    ),
                    attempts_made=iteration,
                )
            }

        # --- post-processing ---

        plan.plan_mode = mode
        # strip fields the LLM was told not to populate but may have
        # filled anyway
        _strip_reserved_fields(plan, mode)

        log.info(
            '[planner] plan emitted: %d steps, mode=%s',
            len(plan.steps),
            mode,
        )
        return {'pending_plan': plan}

    except Exception as exception:
        log.exception('[planner] planning failed')
        return {
            'error': GraphError(
                error_type='planning_failure',
                source_node='planner',
                reason=str(exception),
                attempts_made=iteration,
            )
        }
