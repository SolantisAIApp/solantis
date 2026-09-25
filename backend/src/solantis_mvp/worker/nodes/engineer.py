"""Engineer node: writes code cells in the step notebook.

Runs an LLM agent that reads the notebook, drafts a solution script,
structures it into notebook cells, and validates the result. Marks the
step completed when validate passes, otherwise routes to the executor.
"""

import json
import logging

from langchain_core.messages import ToolMessage
from langchain_core.runnables import Runnable
from langgraph.types import Command, Send

from solantis_mvp.helpers.file_storage import build_notebook_s3_key
from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.llm_config import get_engineer_llm
from solantis_mvp.worker.helpers.llm_cost import (
    format_cost,
    measure_node_runtime,
    record_llm_call,
)
from solantis_mvp.worker.helpers.notebook_builder import replace_task_cell
from solantis_mvp.worker.helpers.notebook_executor import load_executed_notebook
from solantis_mvp.worker.helpers.operators import (
    find_operator,
    write_operator_functions_text,
    write_operator_parameters_text,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)
from solantis_mvp.worker.tools.notebook_tools import (
    edit_code_cell,
    edit_markdown_cell,
    read_notebook,
    read_notebook_cell,
    validate,
    write_code_cell,
    write_markdown_cell,
    write_script,
)
from solantis_mvp.worker.tools.operator_tools import read_operator_source

log = logging.getLogger('solantis.graph')

# expected normal run: ~8-15 tool calls (1 read_notebook +
# 1-2 read_notebook_cell + 1 write_script + 3-6 write cells +
# 0-2 edits + 1-3 validate). 20 gives headroom.
MAX_ITERATIONS = 20
MAX_VALIDATE_BUDGET = 3


def _run_engineer_agent_loop(
    llm: Runnable,
    tools: list,
    notebook_uri: str,
    injected_args: dict,
    correction_context: dict | None = None,
) -> tuple[bool, bool, str | None]:
    """Run the manual tool-calling loop for the engineer agent.

    Args:
        llm: LLM instance with tools bound.
        tools: List of LangChain tools.
        notebook_uri: Path to the notebook file.
        injected_args: Args merged into every tool call. Each tool
            only uses the args it defines via InjectedToolArg — extra
            args are ignored by LangChain's invoke.
        correction_context: If set, use a fix prompt with
            failed_cell_index and error_traceback from a previous
            executor failure; with an operator, e.g. 'web_lookup', the
            operator fix prompt, else the engineer step's fix prompt.

    Returns:
        (success, forced_submission, failure_reason):
        - success=True when validate returned passed=True
        - forced_submission=True when validate budget was exhausted
        - failure_reason is a human-readable string on failure
    """
    system_version = settings.engineer_system_prompt_version
    system_key = f'v{system_version}_engineer_system'

    # the operator the notebook runs, e.g. 'web_lookup'; None on a first
    # run and for an engineer step
    operator = (
        correction_context.get('operator') if correction_context else None
    )
    # select the user prompt: an operator fix, an engineer step's fix, or
    # a first run
    if correction_context is not None and operator is not None:
        user_version = settings.engineer_operator_fix_user_prompt_version
        user_key = f'v{user_version}_engineer_operator_fix_user'
        # the error, plus the operator context: what each operator
        # parameter means and the operator functions in call order
        user_values = {
            user_key: {
                'failed_cell_index': correction_context['failed_cell_index'],
                'error_traceback': correction_context['error_traceback'],
                'operator_functions': write_operator_functions_text(operator),
                'operator_parameters': write_operator_parameters_text(operator),
            }
        }
    elif correction_context is not None:
        user_version = settings.engineer_correction_user_prompt_version
        user_key = f'v{user_version}_engineer_correction_user'
        user_values = {
            user_key: {
                'failed_cell_index': correction_context['failed_cell_index'],
                'error_traceback': correction_context['error_traceback'],
            }
        }
    else:
        user_version = settings.engineer_user_prompt_version
        user_key = f'v{user_version}_engineer_user'
        user_values = {}

    # build the prompt messages for the agent
    messages = build_prompt_messages(
        [system_key, user_key],
        user_values,
    )

    # map tool names to tool functions for dispatch in the loop
    tool_map = {tool.name: tool for tool in tools}
    validate_calls = 0

    # run the agent tool loop for a maximum of MAX_ITERATIONS
    for iteration in range(MAX_ITERATIONS):
        response = llm.invoke(messages)
        messages.append(response)

        # log token usage and cost, and add the call to the run's cost table
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call('engineer', model, response.usage_metadata)
            log.info(
                '💰 [engineer] iteration=%d model=%s usage=%s cost=%s',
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
            log.warning('[engineer] reasoning: %s', reasoning)

        # agent stopped calling tools before validate passed
        if not response.tool_calls:
            return (False, False, 'agent stopped without calling validate')

        for tool_call in response.tool_calls:
            log.warning(
                '[engineer] calling tool=%s args=%s',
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
                # (notebook_uri, step_id, parameters — hidden from the
                # LLM via InjectedToolArg)
                merged_args = {**tool_call['args'], **injected_args}
                result_str = tool_fn.invoke(merged_args)

            # log a preview of the tool result so the loop's trace is
            # readable without dumping the full JSON payload
            log.info(
                '[engineer] tool=%s result=%s',
                tool_call['name'],
                result_str[:400] + ('…' if len(result_str) > 400 else ''),
            )

            # track validate calls and check for pass/budget
            if tool_call['name'] == 'validate':
                validate_calls += 1
                try:
                    result_dict = json.loads(result_str)
                except (json.JSONDecodeError, TypeError):
                    result_dict = {}

                # validate passed and wrote the output: the step is done
                if result_dict.get('passed'):
                    return (True, False, None)

                # check if the validate budget is exhausted
                elif validate_calls >= MAX_VALIDATE_BUDGET:
                    log.warning(
                        '[engineer] validate budget exhausted (%d calls)',
                        validate_calls,
                    )
                    return (
                        False,
                        True,
                        f'validate budget exhausted after '
                        f'{validate_calls} failed calls',
                    )

            messages.append(
                ToolMessage(
                    content=result_str,
                    tool_call_id=tool_call['id'],
                )
            )

    # loop exhausted without validate passing
    return (
        False,
        False,
        f'agent exceeded iteration cap ({MAX_ITERATIONS}) without terminating',
    )


@measure_node_runtime('engineer')
def engineer(worker_state: StepWorkerState) -> Command:
    """Write step code into the step notebook via an LLM agent.

    Runs the agent on the notebook the scaffolder built. On re-entry
    after executor failure, runs the agent with a correction prompt.
    When validate passes, the output dataset is written and the step goes to
    step_dispatcher as completed; otherwise it routes to the executor.

    Args:
        worker_state: StepWorkerState with notebook_uri set by the
            notebook scaffolder.

    Returns:
        Command routing to step_dispatcher with the step completed when
        validate passed, or to executor when it did not.
    """
    step = worker_state.step
    is_correction = len(worker_state.code_attempts) > 0

    log.info(
        '🛠️  [engineer] step=%r correction=%s',
        step.step_id,
        is_correction,
    )

    # first failure for a reuse_status='reuse' step in the full
    # dataset graph: replace the task cell so it reflects the
    # full-mode step fields rather than the sample-mode ones written
    # by the sample run's engineer
    is_first_reuse_failure = (
        is_correction
        and len(worker_state.code_attempts) == 1
        and getattr(step, 'reuse_status', None) == 'reuse'
    )
    if is_first_reuse_failure:
        log.info(
            '🛠️  [engineer] step=%r first reuse failure, '
            'replacing task cell with full-mode step',
            step.step_id,
        )
        assert worker_state.notebook_uri is not None
        replace_task_cell(worker_state.notebook_uri, step)

    # an operator step back from the executor with an error: the engineer
    # fixes the failed run's notebook, which shows every output up to the
    # error, and can read the operator's code
    operator = find_operator(step)
    is_operator_fix = is_correction and operator is not None
    if is_operator_fix:
        assert worker_state.notebook_uri is not None
        # replace local notebook in tmp with executed notebook from S3
        # notebook_uri now points to the executed notebook
        loaded = load_executed_notebook(
            worker_state.notebook_uri,
            worker_state.user_id,
            worker_state.run_id,
            worker_state.graph_mode,
        )
        log.info(
            "🛠️  [engineer] step=%r operator fix, failed run's notebook "
            'loaded=%s',
            step.step_id,
            loaded,
        )

    # the agent's tools for reading, writing and validating the notebook
    tools = [
        read_notebook,
        read_notebook_cell,
        write_script,
        write_markdown_cell,
        write_code_cell,
        edit_code_cell,
        edit_markdown_cell,
        validate,
    ]
    if is_operator_fix:
        tools.append(read_operator_source)

    llm = get_engineer_llm()
    llm_with_tools = llm.bind_tools(tools).bind(
        cache_control={'type': 'ephemeral'},
    )

    # build injected args — these are merged into every tool call
    # and hidden from the LLM via InjectedToolArg. Each tool only
    # uses the args matching its signature; extras are ignored.
    # `parameters` is passed to Papermill by the validate tool to
    # override the notebook's parameters cell defaults.
    parameters = {
        'input_path': step.input_dataset_uri,
        'output_path': step.output_dataset_uri,
        'dataset_profile': (
            worker_state.dataset_profile.model_dump()
            if worker_state.dataset_profile is not None
            else None
        ),
    }
    injected_args = {
        'notebook_uri': worker_state.notebook_uri,
        'step_id': step.step_id,
        'parameters': parameters,
        'user_id': worker_state.user_id,
        'run_id': worker_state.run_id,
        'graph_mode': worker_state.graph_mode,
    }

    # on re-entry after executor failure, build correction context
    # from the last code attempt's error. The executor stores the
    # traceback in CodeAttempt.error and the failing cell index in
    # CodeAttempt.cell_index.
    correction_context = None
    if is_correction:
        last_attempt = worker_state.code_attempts[-1]
        correction_context = {
            'failed_cell_index': last_attempt.cell_index,
            'error_traceback': last_attempt.error,
            # the operator the notebook runs, None for an engineer step
            'operator': operator,
        }

    success, forced_submission, failure_reason = _run_engineer_agent_loop(
        llm=llm_with_tools,
        tools=tools,
        notebook_uri=worker_state.notebook_uri,  # type: ignore[arg-type]
        injected_args=injected_args,
        correction_context=correction_context,
    )

    # validate passed and already wrote the output dataset: mark the step
    # completed
    if success:
        log.info(
            '✅ [engineer] step=%r validation passed',
            step.step_id,
        )
        # the output file is written: a pass means every cell ran without
        # error, the last one writing df to output_path, which is this
        # output_dataset_uri; the assert narrows its optional type
        assert step.output_dataset_uri is not None
        # where validate uploaded the notebook it ran, e.g.
        # s3://bucket/user_id/run_id/intermediary/step_1_notebook.ipynb
        notebook_s3_uri = f's3://{settings.aws_data_bucket}/' + (
            build_notebook_s3_key(
                worker_state.notebook_uri,  # type: ignore[arg-type]
                worker_state.user_id,
                worker_state.run_id,
                worker_state.graph_mode,
            )
        )
        return Command(
            goto='step_dispatcher',
            update={
                'step_statuses': [
                    StepStatus(
                        step_id=step.step_id,
                        status='completed',
                        output_dataset_uri=step.output_dataset_uri,
                        notebook_uri=notebook_s3_uri,
                        attempts=len(worker_state.code_attempts),
                    )
                ],
            },
        )

    if forced_submission:
        log.warning(
            '⚠️  [engineer] step=%r forced submission: %s',
            step.step_id,
            failure_reason,
        )
    else:
        log.error(
            '❌ [engineer] step=%r agent failure: %s',
            step.step_id,
            failure_reason,
        )

    # TODO: the executor runs the notebook again although its last validate
    # failed, only to get an error we already have; wasteful, fix it
    # no pass: route to executor — it runs the notebook, marks the step
    # completed if it passes, or sends the error back to the engineer as a
    # correction prompt
    # the worker state goes on unchanged; notebook_uri is the notebook
    # the agent edited
    return Command(
        goto=Send('executor', worker_state),
    )
