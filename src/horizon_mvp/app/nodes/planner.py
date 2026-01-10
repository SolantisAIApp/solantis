import json
import re
from pathlib import Path
from typing import Optional

from langgraph.runtime import Runtime

from horizon_mvp.app.helpers.llm_config import get_planner_llm
from horizon_mvp.app.schemas.context import ContextSchema
from horizon_mvp.app.schemas.state import (
    FinalResponse,
    GraphState,
    WorkflowState,
)

# initialize the configured LLM without tools as module level variable
_planner_llm = get_planner_llm()  # Claude Sonnet 4.5

# DEV ONLY: reuse a previously generated imputed file and bypass LLM.
# pass the string to the confidence scorer tmp output path here.
# NOTE: this needs to be updated when tmp was cleared by OS.
REUSE_IMPUTED_PATH = (
    '/tmp/horizon_mvp/420/7813327b-6910-4fe9-be8e-a807702b6e1e/target/'
    'v000_confidence_scorer_add_confidence_20260110170613.parquet'
)

# REUSE_IMPUTED_PATH = None
# TODO: DEV end here remove this if no testing without planner required.


def _parse_final_llm_response(content: str) -> tuple[Optional[dict], str]:
    """Extract JSON block and response text from LLM response.

    Args:
        content: LLM response text containing optional JSON block and prose

    Returns:
        Tuple of (json_dict, text_without_json)
        - json_dict: Parsed JSON object if found, None otherwise
        - text_without_json: Response text with JSON block removed
    """
    # matches markdown code fence with flexible whitespace and case
    # ```json or ```JSON, captures entire JSON object between fences
    # captures all content until last closing fence
    json_pattern = r'```\s*json\s*\n?(\{.*\})\s*\n?```'

    # search with case-insensitive and dotall flags for robust matching
    match = re.search(json_pattern, content, re.DOTALL | re.IGNORECASE)

    json_output = None
    text_output = content

    if match:
        # extract the JSON content between fences
        json_str = match.group(1)
        try:
            json_output = json.loads(json_str)
            # remove JSON block from content to get prose-only text
            text_output = re.sub(
                json_pattern, '', content, flags=re.DOTALL | re.IGNORECASE
            )
        except json.JSONDecodeError:
            # if JSON parsing fails, leave json_output as None
            pass

    # clean up extra whitespace
    text_output = text_output.strip()

    return json_output, text_output


def planner(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """
    Planner node V0 - basic integration test

    Receives:
    - messages from state (includes debug HumanMessage for now)

    Returns:
    - LLM response with tool calls or final answer
    """
    # DEV ONLY: bypass planner LLM and reuse an existing imputed file.
    if REUSE_IMPUTED_PATH:
        if not Path(REUSE_IMPUTED_PATH).exists():
            raise ValueError(f'Reuse path does not exist: {REUSE_IMPUTED_PATH}')
        return {
            'workflow_state': WorkflowState(
                prompt_ids=[],
                working_target_uri=REUSE_IMPUTED_PATH,
                final_response=FinalResponse(
                    json_output=None,
                    text_output=None,
                    result_dataset_uri=None,
                    postprocess=None,
                ),
            )
        }
    # TODO: remove the above DEV ONLY code once the planner needs to be tested
    # again, LLM 'turned off' to save costs.

    messages = state.messages  # access messages from state
    tools = runtime.context.tools  # get list of all tools from context

    # bind the sandboxed repl tool to the planner LLM
    planner_tools = [tool for tool in tools if tool.name == 'python_repl']

    # bind planner tools to the planner LLM
    llm_with_tools = _planner_llm.bind_tools(planner_tools)

    # invoke the LLM with tools with the messages from state
    # V1: consider streaming this LLM call for better performance
    response = llm_with_tools.invoke(messages)

    # completion flow: LLM is done (no tool calls in response)
    if not response.tool_calls:
        # parse the final response to extract JSON and text
        # handle content type union (str | list | None)
        content = response.content if isinstance(response.content, str) else ''
        json_output, text_output = _parse_final_llm_response(content)

        # get working_target_uri from workflow_state
        working_target_uri = (
            state.workflow_state.working_target_uri
            if state.workflow_state
            else None
        )

        # check if file was actually created by tool execution
        if working_target_uri and not Path(working_target_uri).exists():
            # file not created - tool execution failed
            error_postprocess = {
                'dtype_casts': [],
                'dtype_incompat': [],
                'errors': [
                    {
                        'node': 'planner',
                        'type': 'file_not_created',
                        'message': (
                            f'Output file not created at {working_target_uri}'
                        ),
                        'severity': 'critical',
                    }
                ],
            }

            return {
                'messages': [response],
                'workflow_state': WorkflowState(
                    prompt_ids=[],
                    working_target_uri=None,  # signal no output
                    final_response=FinalResponse(
                        json_output=json_output,
                        text_output=text_output,
                        result_dataset_uri=None,
                        postprocess=error_postprocess,
                    ),
                ),
            }

        # file exists - normal success path
        return {
            'messages': [response],
            'workflow_state': WorkflowState(
                prompt_ids=[],
                working_target_uri=working_target_uri,
                final_response=FinalResponse(
                    json_output=json_output,
                    text_output=text_output,
                    # result_dataset_uri set by confidence_scorer
                    # postprocess set by confidence_scorer
                ),
            ),
        }

    # agentic loop flow: LLM has tool calls, continue planner→executor cycle
    # graph routes to executor, which returns results back to planner
    return {'messages': [response]}
