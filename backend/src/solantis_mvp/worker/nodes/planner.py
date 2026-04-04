import json
import re
from pathlib import Path
from typing import Optional

from langchain_core.messages import AIMessage
from langgraph.runtime import Runtime

from solantis_mvp.config import settings as app_settings
from solantis_mvp.helpers.file_storage import (
    load_reuse_artifacts,  # TODO: DEBUG ONLY - REMOVE BEFORE PROD
    upload_to_s3,
)
from solantis_mvp.worker.helpers.llm_config import get_planner_llm
from solantis_mvp.worker.helpers.prompt_builder import (
    build_prompt_messages,
)
from solantis_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
)
from solantis_mvp.worker.schemas.context import ContextSchema
from solantis_mvp.worker.schemas.state import (
    FinalResponse,
    GraphState,
    WorkflowState,
)

# TODO: DEBUG ONLY - REMOVE BEFORE PROD
# Bypasses the planner LLM and downloads a fixed S3 output for testing
# preprocessing and postprocessing nodes without running the planner.
# Set REUSE_PLANNER_OUTPUT to True and point REUSE_PLANNER_OUTPUT_URI at one
# of the keys below to switch datasets.
REUSE_PLANNER_OUTPUT = False

_REUSE_PROPERTIES = {
    'parquet': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/6bbea466-e0bc-46c1-b957-7144b8533d88/intermediary/v000_planner_imputed_output_20260404204341.parquet',
    'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/6bbea466-e0bc-46c1-b957-7144b8533d88/outputs/v000_graph_output_handler_text_summary_20260404204505.md',
}
_REUSE_POSITIONS = {
    'parquet': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/8f0a2873-1942-4e50-9af0-75854873da0c/intermediary/v000_planner_imputed_output_20260403114453.parquet',
    'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/8f0a2873-1942-4e50-9af0-75854873da0c/outputs/v000_graph_output_handler_text_summary_20260403115536.md',
}
_REUSE_ML_METADATA = {
    'parquet': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/15c732b7-9043-4dd2-b8f7-0872f57db8fb/intermediary/v000_planner_imputed_output_20260403132022.parquet',
    'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/15c732b7-9043-4dd2-b8f7-0872f57db8fb/outputs/v000_graph_output_handler_text_summary_20260403132227.md',
}
# set to one of the dicts above to select which dataset to reuse
REUSE_PLANNER_OUTPUT_URI = _REUSE_PROPERTIES
# TODO: DEBUG END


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


def _build_planner_prompts(
    sources_metadata: list,
    working_target_uri: str,
    output_path: str,
) -> list:
    """Build planner prompt messages for one LLM invocation.

    Args:
        sources_metadata: list of SourceMetadata with uri and
            source_handle for each user-supplied source
        working_target_uri: local path to the target dataset
            the LLM reads from
        output_path: local path the LLM is instructed to
            write its imputed result to

    Returns:
        List of formatted LangChain messages (system + user).
    """
    # build handle → path mapping for provenance annotation
    source_list_lines = []
    for src in sources_metadata:
        handle = src.semantic_handle or src.source_handle
        source_list_lines.append(f'- "{handle}" → {src.uri}')
    source_list = '\n'.join(source_list_lines)

    # define prompts to pass to planner LLM from environment variables
    system_prompt_version = app_settings.planner_system_prompt_version
    user_prompt_version = app_settings.planner_user_prompt_version
    system_prompt_id = f'planner_{system_prompt_version}_system'
    user_prompt_id = f'planner_{user_prompt_version}_user'

    # build prompt messages from the prompts defined above, passing values
    # to insert into user prompt
    return build_prompt_messages(
        prompt_ids=[system_prompt_id, user_prompt_id],
        values_by_prompt={
            system_prompt_id: {},
            user_prompt_id: {
                'target_path': working_target_uri,
                'source_path': sources_metadata[0].uri,
                'source_list': source_list,
                'output_path': output_path,
            },
        },
    )


def planner(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """
    Planner node V0 - basic integration test

    Receives:
    - messages from state (includes debug HumanMessage for now)

    Returns:
    - LLM response with tool calls or final answer
    Raises:
    - ValueError if raw_state, workflow_state, or sources_metadata is missing
    - ValueError if working_target_uri is missing
    """
    # TODO: DEBUG ONLY - REMOVE BEFORE PROD
    if REUSE_PLANNER_OUTPUT:
        if state.workflow_state is None:
            raise ValueError('workflow_state required for planner reuse')
        parquet_path, text_output = load_reuse_artifacts(
            REUSE_PLANNER_OUTPUT_URI
        )
        return {
            'messages': [AIMessage(content='')],
            'workflow_state': state.workflow_state.model_copy(
                update={
                    'working_target_uri': parquet_path,
                    'text_output': text_output,
                },
            ),
        }
    # TODO: DEBUG END

    # first invocation: build prompts from templates and set
    # working_target_uri to the planner output path.
    # re-entry from executor: use accumulated messages from
    # state — prompts + prior LLM responses + tool results.
    is_first_invocation = not state.messages

    if is_first_invocation:
        if state.raw_state is None:
            raise ValueError('raw_state required for planner')
        if state.workflow_state is None:
            raise ValueError('workflow_state required for planner')
        if not state.raw_state.sources_metadata:
            raise ValueError('sources_metadata required for planner')
        if state.workflow_state.working_target_uri is None:
            raise ValueError('working_target_uri required for planner')

        # generate output path — the planner LLM infers format
        # from the extension, changing ext changes the format
        planner_output_path = generate_tmp_path(
            user_id=state.input_state.user_id,
            run_id=state.input_state.run_id,
            file_type='target',
            node_name='planner',
            step_name='imputed_output',
            ext='parquet',
        )
        Path(planner_output_path).parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        messages = _build_planner_prompts(
            sources_metadata=(state.raw_state.sources_metadata),
            working_target_uri=(state.workflow_state.working_target_uri),
            output_path=str(planner_output_path),
        )
    else:
        messages = state.messages
        # planner output path already in state from first
        # invocation — read it for the completion path
        if (
            state.workflow_state is None
            or state.workflow_state.working_target_uri is None
        ):
            raise ValueError(
                'working_target_uri must be set on '
                'workflow_state by first invocation'
            )
        planner_output_path = state.workflow_state.working_target_uri

    tools = runtime.context.tools  # get list of all tools from context

    # bind the sandboxed repl tool to the planner LLM
    planner_tools = [tool for tool in tools if tool.name == 'python_repl']

    # initialize LLM only when actually needed (lazy initialization)
    planner_llm = get_planner_llm()  # Claude Sonnet 4.5

    # bind planner tools to the planner LLM
    llm_with_tools = planner_llm.bind_tools(planner_tools)

    # invoke the LLM with tools with the messages from state
    # V1: consider streaming this LLM call for better performance
    response = llm_with_tools.invoke(messages)

    # first invocation: return prompt messages + LLM response
    # so the full conversation is written to graph state.
    # planner→executor loop: only return the new LLM response
    # — prior messages are already in graph state.
    return_messages = (
        [*messages, response] if is_first_invocation else [response]
    )

    # completion flow: LLM is done (no tool calls in response)
    if not response.tool_calls:
        # parse the final response to extract JSON and text
        # handle content type union (str | list | None)
        content = response.content if isinstance(response.content, str) else ''
        json_output, text_output = _parse_final_llm_response(content)

        # check if file was actually created by tool execution
        # TODO: planner should not surface errors on FinalResponse
        # directly. Future: evaluator node inspects planner output,
        # retries up to max attempts, and only the evaluator sets
        # errors on FinalResponse when all retries are exhausted.
        if planner_output_path and not Path(planner_output_path).exists():
            # file not created - tool execution failed
            err_final = FinalResponse(
                errors=[
                    {
                        'node': 'planner',
                        'type': 'file_not_created',
                        'message': (
                            f'Output file not created at {planner_output_path}'
                        ),
                        'severity': 'critical',
                    }
                ],
            )
            if state.workflow_state is not None:
                err_ws = state.workflow_state.model_copy(
                    update={
                        'working_target_uri': None,
                        'json_output': json_output,
                        'text_output': text_output,
                        'final_response': err_final,
                    },
                )
            else:
                err_ws = WorkflowState(
                    working_target_uri=None,
                    json_output=json_output,
                    text_output=text_output,
                    final_response=err_final,
                )
            return {
                'messages': return_messages,
                'workflow_state': err_ws,
            }

        # file exists - normal success path

        # Upload intermediary file to S3 for persistence
        if planner_output_path:
            upload_to_s3(
                local_path=planner_output_path,
                bucket=app_settings.aws_data_bucket,
                region=app_settings.aws_region,
                folder='intermediary',
                max_retries=1,
            )

        if state.workflow_state is None:
            raise ValueError('workflow_state required for planner completion')
        return {
            'messages': return_messages,
            'workflow_state': state.workflow_state.model_copy(
                update={
                    'working_target_uri': planner_output_path,
                    'json_output': json_output,
                    'text_output': text_output,
                },
            ),
        }

    # agentic loop flow: LLM has tool calls, continue
    # planner→executor cycle. graph routes to executor,
    # which returns results back to planner.
    result: dict = {'messages': return_messages}

    # on first invocation, advance working_target_uri to the
    # planner output path so downstream nodes (and re-entry)
    # can track where the planner writes its result
    if is_first_invocation and state.workflow_state:
        result['workflow_state'] = state.workflow_state.model_copy(
            update={
                'working_target_uri': planner_output_path,
            },
        )

    return result
