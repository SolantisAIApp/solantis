"""Templating engineer node for the imputation core subgraph.

Builds a per-step Jupyter notebook, runs an LLM agent to write
assertion-based validation code into the validation cell, and routes
to the coding_engineer on success.
"""

import json
import logging

import nbformat
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.llm_config import get_templating_engineer_llm
from solantis_mvp.worker.helpers.notebook_builder import build_step_notebook
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.state import GraphError
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)
from solantis_mvp.worker.tools.notebook_tools import (
    modify_notebook_cell,
    read_notebook_cell,
)

log = logging.getLogger('horizon.graph')

# Max LLM calls per agent run (number of agent tool calls, 4 are expected)
MAX_ITERATIONS = 8
# Max full notebook-rebuild-and-retry cycles (agent invocations, 1 is expected)
# TODO: post-MVP replace with template_reviewer feedback loop (#321) for now
# we retry the agent without any prompt changes 3 times
MAX_ATTEMPTS = 3


def _run_templating_agent_loop(
    llm,
    tools: list,
    notebook_uri: str,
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

        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            log.info(
                '[templating_engineer] iteration=%d usage=%s',
                iteration,
                json.dumps(response.usage_metadata, default=str, indent=None),
            )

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
            log.info(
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
                # invoke the tool function with the tool call arguments
                result_str = tool_fn.invoke(tool_call['args'])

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


def templating_engineer(worker_state: StepWorkerState) -> Command:
    """Build a step notebook and run the LLM agent to write validation code.

    On success, routes to coding_engineer. On failure after MAX_ATTEMPTS,
    returns a GraphError to step_dispatcher.

    Args:
        worker_state: StepWorkerState delivered by the step dispatcher
            via Send, with the step's input_dataset_uri and
            output_dataset_uri already resolved.

    Returns:
        Command routing to coding_engineer on success, or
        step_dispatcher on failure.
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
        notebook_path = build_step_notebook(step, worker_state.dataset_profile)

        # define tools and pass notebook uri as an internal argument
        read_tool = read_notebook_cell.bind(notebook_uri=notebook_path)
        modify_tool = modify_notebook_cell.bind(notebook_uri=notebook_path)

        llm = get_templating_engineer_llm()
        llm_with_tools = llm.bind_tools([read_tool, modify_tool]).bind(
            cache_control={'type': 'ephemeral'},
        )
        # run the templating agent tool loop
        success, last_failure_reason = _run_templating_agent_loop(
            llm=llm_with_tools,
            tools=[read_tool, modify_tool],
            notebook_uri=notebook_path,
        )

        if success:
            log.info(
                '✅ [templating_engineer] step=%r succeeded on attempt=%d',
                step.step_id,
                attempt_number,
            )
            # on success, route to the coding engineer and pass the notebook uri
            return Command(
                goto='coding_engineer',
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
