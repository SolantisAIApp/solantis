"""Templating engineer node for the imputation core subgraph.

Builds a per-step Jupyter notebook, runs an LLM agent to write
assertion-based validation code into the validation cell, and routes
to the engineer on success.
"""

import json
import logging
from typing import cast

import nbformat
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.runnables import Runnable
from langgraph.types import Command, Send

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.llm_config import get_templating_engineer_llm
from solantis_mvp.worker.helpers.llm_cost import (
    format_cost,
    measure_node_runtime,
    record_llm_call,
    record_unmeasured_call,
)
from solantis_mvp.worker.helpers.notebook_builder import (
    build_step_notebook,
    prepare_adapt_notebook,
    render_validation_markdown,
    strip_code_and_task_cells,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.engineer_models import ReuseDecision
from solantis_mvp.worker.schemas.state import GraphError
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)
from solantis_mvp.worker.tools.notebook_tools import (
    modify_notebook_cell,
    read_notebook_cell,
)

log = logging.getLogger('solantis.graph')

# Max LLM calls per agent run (number of agent tool calls, 4 are expected)
MAX_ITERATIONS = 8
# Max full notebook-rebuild-and-retry cycles (agent invocations, 1 is expected)
# TODO: post-MVP replace with template_reviewer feedback loop (#321) for now
# we retry the agent without any prompt changes 3 times
MAX_ATTEMPTS = 3


def _run_templating_agent_loop(
    llm: Runnable,
    tools: list,
    notebook_uri: str,
    injected_args: dict,
) -> tuple[bool, str | None]:
    """Run the manual tool-calling loop for the templating engineer agent.

    Args:
        llm: LLM instance with tools bound.
        tools: List of LangChain tools (with notebook_uri injected).
        notebook_uri: Path to the notebook file to write to.

    Returns:
        (success, failure_reason) — success is True when the agent
        wrote a valid, non-empty validation cell and terminated
        cleanly.
    """
    system_version = settings.templating_engineer_system_prompt_version
    user_version = settings.templating_engineer_user_prompt_version
    system_key = f'v{system_version}_templating_engineer_system'
    user_key = f'v{user_version}_templating_engineer_user'

    # build the prompt messages for the agent
    messages = build_prompt_messages(
        [system_key, user_key],
        {user_key: {'notebook_uri': notebook_uri}},
    )

    tool_map = {tool.name: tool for tool in tools}
    # track last modify_notebook_cell tool calls, used for loop termination
    # if there is a last modify_notebook_cell tool call, and it was successful,
    # the agent has written a valid validation cell and terminated cleanly, so
    # we can exit the loop
    last_modify_result: dict | None = None

    # run the agent tool loop for a maximum of MAX_ITERATIONS
    for iteration in range(MAX_ITERATIONS):
        response = llm.invoke(messages)
        messages.append(response)

        # log token usage and cost, and add the call to the run's cost table
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call(
                'templating_engineer', model, response.usage_metadata
            )
            log.info(
                '💰 [templating_engineer] iteration=%d model=%s usage=%s '
                'cost=%s',
                iteration,
                model,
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
            log.warning('[templating_engineer] reasoning: %s', reasoning)

        # if the agent did not return tool calls, check if the last
        # modify_notebook_cell tool call was successful and exit the loop if
        # it was, otherwise return an error message
        if not response.tool_calls:
            if (
                last_modify_result
                and last_modify_result.get('status') == 'success'
            ):
                # exit the loop if the last modify_notebook_cell tool call was
                # successful
                break
            return (
                False,
                'agent stopped with text but never called modify_notebook_cell'
                if last_modify_result is None
                else f'last modify_notebook_cell returned error: '
                f'{last_modify_result.get("error")} and agent stopped '
                f'without correcting',
            )

        for tool_call in response.tool_calls:
            log.warning(
                '[templating_engineer] calling tool=%s args=%s',
                tool_call['name'],
                json.dumps(tool_call['args'], default=str),
            )
            tool_fn = tool_map.get(tool_call['name'])
            if tool_fn is None:
                result_str = json.dumps(
                    {'error': f'Unknown tool: {tool_call["name"]}'}
                )
            else:
                # merge LLM-supplied args with node-injected args
                # (notebook_uri, hidden from the LLM via InjectedToolArg)
                merged_args = {**tool_call['args'], **injected_args}
                result_str = tool_fn.invoke(merged_args)

            # log a preview of the tool result so the loop's trace is
            # readable without dumping the full JSON payload
            log.info(
                '[templating_engineer] tool=%s result=%s',
                tool_call['name'],
                result_str[:400] + ('…' if len(result_str) > 400 else ''),
            )

            # if the tool call is for modify_notebook_cell, update the last
            # modify_notebook_cell tool call result
            if tool_call['name'] == 'modify_notebook_cell':
                try:
                    # parse the tool call result as JSON
                    last_modify_result = json.loads(result_str)
                except (json.JSONDecodeError, TypeError):
                    last_modify_result = {'error': result_str}

            messages.append(
                ToolMessage(content=result_str, tool_call_id=tool_call['id'])
            )
    else:
        return (
            False,
            f'agent exceeded iteration cap ({MAX_ITERATIONS}) '
            'without terminating',
        )

    # read the notebook from the file system path and check if the validation
    # cell is empty or not
    nb = nbformat.read(notebook_uri, as_version=4)
    # get the validation cell
    validation_cells = [
        cell
        for cell in nb.cells
        if 'validation' in (cell.metadata.get('tags') or [])
    ]
    if not validation_cells or not validation_cells[0].source.strip():
        return (False, 'validation cell empty after agent termination')
    # if no more tool calls are returned and last_modify_result tool call
    # with status success is present return True, (no failure reason)
    return (True, None)


def _run_adapt_loop(
    llm: BaseChatModel,
    tools: list,
    existing_validation_code: str,
    validation_markdown: str,
    revision_note: str,
    injected_args: dict,
) -> tuple[bool, str | None, ReuseDecision | None, bool]:
    """Run the manual tool-calling loop for the adapt-mode templating
    engineer agent.

    Binds the working tools (read_notebook_cell, modify_notebook_cell)
    plus the ReuseDecision schema as a terminal tool. The agent
    terminates by emitting a ReuseDecision tool call; its args become
    the typed decision instance returned to the caller.

    Args:
        llm: Base LLM instance (this helper binds the tools).
        tools: Working tools — read_notebook_cell and
            modify_notebook_cell.
        existing_validation_code: Existing validation code cell source
            from the sample run; rendered into the user prompt.
        validation_markdown: Validation markdown rendered for the
            full-mode step; rendered into the user prompt.
        revision_note: Planner's revision note; rendered into the
            user prompt.
        injected_args: Args merged into every working-tool call,
            hidden from the LLM via InjectedToolArg (must include
            notebook_uri).

    Returns:
        (success, failure_reason, decision, modify_succeeded) —
        success is True when the agent issues a ReuseDecision call
        (or when the iteration-cap fallback produces one).
        modify_succeeded indicates whether any modify_notebook_cell
        call returned status='success' during the loop, used by the
        caller to detect mismatches against decision.adapted.
    """
    # build prompt messages from the configured prompt versions
    system_version = settings.templating_engineer_adapt_system_prompt_version
    user_version = settings.templating_engineer_adapt_user_prompt_version
    system_key = f'v{system_version}_templating_engineer_adapt_system'
    user_key = f'v{user_version}_templating_engineer_adapt_user'

    messages = build_prompt_messages(
        [system_key, user_key],
        {
            user_key: {
                'validation_markdown': validation_markdown,
                'existing_validation_code': existing_validation_code,
                'revision_note': revision_note,
            }
        },
    )

    # bind working tools + ReuseDecision schema as a terminal tool;
    # the agent emits ReuseDecision as a structured tool call to end
    # the loop with typed args
    llm_with_tools = llm.bind_tools(tools + [ReuseDecision]).bind(
        cache_control={'type': 'ephemeral'},
    )

    tool_map = {tool.name: tool for tool in tools}
    modify_succeeded = False

    # ----- agent tool-calling loop -----
    for iteration in range(MAX_ITERATIONS):
        response = llm_with_tools.invoke(messages)
        messages.append(response)

        # log token usage and cost, and add the call to the run's cost table
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call(
                'templating_engineer', model, response.usage_metadata
            )
            log.info(
                '💰 [templating_engineer:adapt] iteration=%d model=%s '
                'usage=%s cost=%s',
                iteration,
                model,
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
            log.warning('[templating_engineer:adapt] reasoning: %s', reasoning)

        # ----- success: agent issued ReuseDecision -----
        # find a ReuseDecision call among this turn's tool calls. its
        # args are the typed structured output (adapted, rationale)
        # that the loop returns to the caller
        decision_call = next(
            (
                call
                for call in (response.tool_calls or [])
                if call['name'] == ReuseDecision.__name__
            ),
            None,
        )
        if decision_call:
            try:
                # construct the typed ReuseDecision from the agent's
                # tool-call args — provider-validated against the schema
                decision = ReuseDecision(**decision_call['args'])
            except Exception as exc:
                return (
                    False,
                    f'ReuseDecision tool call had invalid args: {exc}',
                    None,
                    modify_succeeded,
                )
            return (True, None, decision, modify_succeeded)

        # ----- failure: agent stopped without ReuseDecision -----
        if not response.tool_calls:
            return (
                False,
                'agent stopped without calling ReuseDecision',
                None,
                modify_succeeded,
            )

        # ----- working tool calls: read_notebook_cell, modify_notebook_cell --
        for tool_call in response.tool_calls:
            log.warning(
                '[templating_engineer:adapt] calling tool=%s args=%s',
                tool_call['name'],
                json.dumps(tool_call['args'], default=str),
            )
            tool_fn = tool_map.get(tool_call['name'])
            if tool_fn is None:
                result_str = json.dumps(
                    {'error': f'Unknown tool: {tool_call["name"]}'}
                )
            else:
                merged_args = {**tool_call['args'], **injected_args}
                result_str = tool_fn.invoke(merged_args)

            log.info(
                '[templating_engineer:adapt] tool=%s result=%s',
                tool_call['name'],
                result_str[:400] + ('…' if len(result_str) > 400 else ''),
            )

            # track modify_notebook_cell success so the caller can
            # detect adapted/modify mismatches after the loop returns
            if tool_call['name'] == 'modify_notebook_cell':
                try:
                    modify_result = json.loads(result_str)
                except (json.JSONDecodeError, TypeError):
                    modify_result = {'error': result_str}
                if modify_result.get('status') == 'success':
                    modify_succeeded = True

            messages.append(
                ToolMessage(content=result_str, tool_call_id=tool_call['id'])
            )
    else:
        # ----- iteration cap: force ReuseDecision via structured output -----
        # the agent did not terminate within MAX_ITERATIONS; force a
        # final ReuseDecision via with_structured_output so the
        # caller still gets a typed result
        log.warning(
            '[templating_engineer:adapt] hit iteration cap=%d, '
            'forcing ReuseDecision via with_structured_output',
            MAX_ITERATIONS,
        )
        # TODO: measure structured output calls too; their cost is not in
        # the run's cost table yet, only counted as unmeasured
        record_unmeasured_call('templating_engineer')
        try:
            forced_decision = cast(
                ReuseDecision,
                llm.with_structured_output(ReuseDecision).invoke(
                    messages
                    + [HumanMessage(content='Submit your ReuseDecision now.')]
                ),
            )
        except Exception as exc:
            return (
                False,
                f'forced ReuseDecision failed: {exc}',
                None,
                modify_succeeded,
            )
        return (True, None, forced_decision, modify_succeeded)


def _new_branch(worker_state: StepWorkerState) -> Command:
    """Build a fresh step notebook and run the agent to write
    validation code from scratch.

    Used for sample-mode steps and full-mode steps with
    `reuse_status='new'`. On success, routes to engineer. On
    failure after MAX_ATTEMPTS, returns a GraphError to
    step_dispatcher.
    """
    step = worker_state.step
    last_failure_reason: str | None = None

    for attempt_number in range(1, MAX_ATTEMPTS + 1):
        log.info(
            '🧩 [templating_engineer] step=%r attempt=%d/%d',
            step.step_id,
            attempt_number,
            MAX_ATTEMPTS,
        )

        # build the step notebook
        notebook_path = build_step_notebook(
            step, worker_state.dataset_profile, worker_state.sources_metadata
        )

        tools = [read_notebook_cell, modify_notebook_cell]
        llm = get_templating_engineer_llm()
        llm_with_tools = llm.bind_tools(tools).bind(
            cache_control={'type': 'ephemeral'},
        )
        success, last_failure_reason = _run_templating_agent_loop(
            llm=llm_with_tools,
            tools=tools,
            notebook_uri=notebook_path,
            injected_args={'notebook_uri': notebook_path},
        )

        if success:
            log.info(
                '✅ [templating_engineer] step=%r succeeded on attempt=%d',
                step.step_id,
                attempt_number,
            )
            next_worker_state = worker_state.model_copy(
                update={
                    'notebook_uri': notebook_path,
                    'notebook_status': 'ready',
                }
            )
            # send updated StepWorkerState to the engineer
            return Command(
                goto=Send('engineer', next_worker_state),
                update={
                    'step_statuses': [
                        StepStatus(
                            step_id=step.step_id,
                            status='in_progress',
                            attempts=attempt_number,
                            # dispatch notebook to the engineer so it
                            # can keep working on it
                            notebook_uri=notebook_path,
                        )
                    ],
                },
            )

    log.error(
        '❌ [templating_engineer] step=%r failed after %d attempts: %s',
        step.step_id,
        MAX_ATTEMPTS,
        last_failure_reason,
    )
    # on failure, route to the step dispatcher and set the step status to failed
    # the step dispatcher will then handle the failure
    return Command(
        goto='step_dispatcher',
        update={
            'step_statuses': [
                StepStatus(
                    step_id=step.step_id,
                    status='failed',
                    attempts=MAX_ATTEMPTS,
                )
            ],
            'error': GraphError(
                error_type='template_failure',
                source_node='templating_engineer',
                step_id=step.step_id,
                reason=f'templating engineer failed after {MAX_ATTEMPTS} '
                f'attempts: {last_failure_reason}',
                attempts_made=MAX_ATTEMPTS,
            ),
        },
    )


def _adapt_branch(worker_state: StepWorkerState) -> Command:
    """Evaluate and possibly adapt a sample-run validation cell for a
    `reuse_status='adapt'` step.

    Downloads the sample-run notebook, updates it for full-mode use,
    runs the adapt-mode agent loop, and routes based on the agent's
    decision: adapted=True → strip working cells and route to
    engineer for fresh imputation code; adapted=False → route
    to executor (Papermill overrides parameters at run time).
    """
    step = worker_state.step
    last_failure_reason: str | None = None

    assert worker_state.sample_notebook_uri is not None, (
        f'step {step.step_id}: adapt branch requires sample_notebook_uri'
    )

    for attempt_number in range(1, MAX_ATTEMPTS + 1):
        log.info(
            '🧩 [templating_engineer:adapt] step=%r attempt=%d/%d',
            step.step_id,
            attempt_number,
            MAX_ATTEMPTS,
        )

        # download sample notebook, update parameters and validation
        # markdown cells, re-execute setup cells; capture the existing
        # validation code source for the prompt
        notebook_path, existing_validation_code = prepare_adapt_notebook(
            worker_state.sample_notebook_uri,
            step,
            worker_state.dataset_profile,
        )
        validation_markdown = render_validation_markdown(step)

        # working tools — ReuseDecision schema is bound as an
        # additional terminal tool inside the adapt loop
        tools = [read_notebook_cell, modify_notebook_cell]
        llm = get_templating_engineer_llm()
        # run the adapt agent loop: builds prompt messages, binds the
        # ReuseDecision schema, drives the tool-calling loop, returns
        # the typed decision plus a flag tracking whether a successful
        # modify_notebook_cell call was made during the loop
        success, failure_reason, decision, modify_succeeded = _run_adapt_loop(
            llm=llm,
            tools=tools,
            existing_validation_code=existing_validation_code,
            validation_markdown=validation_markdown,
            revision_note=getattr(step, 'revision_note', '') or '',
            injected_args={'notebook_uri': notebook_path},
        )
        # capture for the GraphError reason emitted after exhausted
        # attempts; values come from the loop (loop-level failure) or
        # the mismatch check below
        last_failure_reason = failure_reason

        if not success or decision is None:
            continue

        # ----- mismatch check: decision.adapted vs. actual edit -----
        # decision.adapted must reflect whether the agent actually
        # modified the validation cell. inconsistency = retry. this
        # also catches the reverse case (notebook modified but
        # decision.adapted=False).
        if decision.adapted != modify_succeeded:
            last_failure_reason = (
                f'decision/edit mismatch: adapted={decision.adapted} but '
                f'modify_succeeded={modify_succeeded}'
            )
            log.warning(
                '🧩 [templating_engineer:adapt] step=%r attempt=%d %s',
                step.step_id,
                attempt_number,
                last_failure_reason,
            )
            continue

        # ----- success: log decision and route -----
        log.info(
            '🧩 [templating_engineer:adapt] step=%r adapted=%s rationale=%s',
            step.step_id,
            decision.adapted,
            decision.rationale,
        )

        # adapted=True (validation cell modified) → strip working
        # cells so engineer scaffolds and writes fresh code.
        # adapted=False (validation cell unchanged) → executor runs
        # the sample-run code as-is with Papermill parameter overrides.
        if decision.adapted:
            strip_code_and_task_cells(notebook_path)
            target_node = 'engineer'
        else:
            target_node = 'executor'

        dispatch_state = worker_state.model_copy(
            update={
                'notebook_uri': notebook_path,
                'notebook_status': 'ready',
            }
        )
        return Command(
            goto=Send(target_node, dispatch_state),
            update={
                'step_statuses': [
                    StepStatus(
                        step_id=step.step_id,
                        status='in_progress',
                        attempts=attempt_number,
                        notebook_uri=notebook_path,
                    )
                ],
            },
        )

    # ----- failure: exhausted attempts, route back to step_dispatcher -----
    log.error(
        '❌ [templating_engineer:adapt] step=%r failed after %d attempts: %s',
        step.step_id,
        MAX_ATTEMPTS,
        last_failure_reason,
    )
    return Command(
        goto='step_dispatcher',
        update={
            'step_statuses': [
                StepStatus(
                    step_id=step.step_id,
                    status='failed',
                    attempts=MAX_ATTEMPTS,
                )
            ],
            'error': GraphError(
                error_type='template_failure',
                source_node='templating_engineer',
                step_id=step.step_id,
                reason=(
                    f'templating engineer adapt failed after '
                    f'{MAX_ATTEMPTS} attempts: {last_failure_reason}'
                ),
                attempts_made=MAX_ATTEMPTS,
            ),
        },
    )


@measure_node_runtime('templating_engineer')
def templating_engineer(worker_state: StepWorkerState) -> Command:
    """Route to the new-notebook or adapt branch based on reuse_status.

    Args:
        worker_state: StepWorkerState delivered by the step dispatcher
            via Send, with the step's input_dataset_uri and
            output_dataset_uri already resolved.

    Returns:
        Command from the selected branch.
    """
    reuse_status = getattr(worker_state.step, 'reuse_status', None)
    if reuse_status == 'adapt':
        return _adapt_branch(worker_state)
    # reuse_status in (None, 'new') — sample mode or full-mode new step
    return _new_branch(worker_state)
