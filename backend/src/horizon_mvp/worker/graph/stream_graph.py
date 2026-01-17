import logging
from json import dumps
from pathlib import Path
from typing import Any, Optional, cast

from langchain_core.messages import AIMessage

# NOTE: DEBUG ONLY - remove later on
from langchain_core.runnables import RunnableConfig

from horizon_mvp.config import settings as app_settings
from horizon_mvp.redis.config import RedisSettings
from horizon_mvp.worker.constants import MISSING_VALUE_MARKERS
from horizon_mvp.worker.graph.build_graph import build_graph
from horizon_mvp.worker.helpers.run_node_logger import RunLogger
from horizon_mvp.worker.helpers.tmp_storage_utils import generate_tmp_path
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import (
    GraphState,
    InputState,
    RunCfg,
    WorkflowState,
)
from horizon_mvp.worker.tools.isolated_repl import create_isolated_repl_tool


def stream_graph(
    input_state: InputState,
    *,
    ctx: Optional[ContextSchema] = None,
    run_cfg: Optional[RunCfg] = None,
) -> dict[str, Any]:
    """Build GraphState, run the compiled graph once, return messages."""
    # configure context passed to nodes
    if ctx is None:
        ctx = ContextSchema(
            missing_value_markers=MISSING_VALUE_MARKERS,
            tools=[],  # will be set below after tool creation
        )

    # create workflow state with V0 planner initial prompt_ids and path to
    # write output file to, this is the path the LLM will write to,
    # the LLM will create the file, it doesn't exist yet.
    working_target_uri = generate_tmp_path(
        user_id='420',
        run_id=input_state.run_id,
        file_type='target',
        node_name='planner',
        step_name='final_imputed',
        ext='csv',  # CSV for v0, later will be parquet
    )
    Path(working_target_uri).parent.mkdir(parents=True, exist_ok=True)
    workflow_state = WorkflowState(
        prompt_ids=['planner_v0_system', 'planner_v0_user'],
        working_target_uri=working_target_uri,
    )

    # build full GraphState with InputState and WorkflowState populated with
    # initial user-submitted S3 dataset paths and prompt_ids
    graph_state = GraphState(
        input_state=input_state,
        workflow_state=workflow_state,
    )

    state = graph_state.model_dump()

    # initialize tools that require cleanup after use
    python_repl_tool, python_repl_instance = create_isolated_repl_tool(
        user_id='420',  # TODO: replace with actual user_id from auth context
        run_id=graph_state.input_state.run_id,
    )

    # pass tools to context
    ctx.tools = [python_repl_tool]

    # build the graph
    redis_settings = RedisSettings(
        redis_url=app_settings.redis_checkpoint_url,
        # ttl passed through the environment variable CHECKPOINT_TTL_SECONDS
        ttl_seconds=app_settings.checkpoint_ttl_seconds,
    )
    graph = build_graph(redis_settings)

    # build checkpointer runtime config
    if run_cfg is None:
        run_cfg = RunCfg(
            thread_id=graph_state.input_state.run_id,
            # NOTE: this doesn't show up in Redis namespace, there is not much
            # documentation on it, when there's time investigate further.
            checkpoint_ns=f'true-impute-graph-{app_settings.app_env.value}',
        )
    # cast to RunnableConfig to meet graph.stream signature
    # Recursion limit: 100 (default: 25)
    # Allows multi-step exploration, imputation, and verification
    cfg = cast(
        RunnableConfig,
        {
            'configurable': run_cfg.model_dump(),
            'recursion_limit': 100,  #  25 is the default
        },
    )
    # build node logger
    logger = RunLogger(
        run_id=graph_state.input_state.run_id,
        logs_bucket=app_settings.aws_logs_bucket,  # logs in S3 bucket
        user_id='420',  # mock, later the actual user id
    )
    outputs = None  # Initialize outputs to None before the loop
    logs_uri = None  # track if cleanup already happened
    try:
        # stream the graph
        for mode, event in graph.stream(
            input=state,
            context=ctx,
            config=cfg,
            stream_mode=['values', 'debug'],
        ):
            if mode == 'debug':
                logger.debug(event)
            if mode == 'values':
                outputs = event
                logger.values(outputs)

        # return final response if available, otherwise full message history
        # workflow_state is a Pydantic model from nodes
        workflow_state = outputs.get('workflow_state') if outputs else None  # type: ignore[assignment]
        final_response = (
            workflow_state.final_response if workflow_state else None
        )

        # if final_response is populated, return structured output for API
        if final_response:
            return {
                'final_response': final_response.model_dump(),
                'run_id': graph_state.input_state.run_id,
            }

        # return last AI message content, or all messages if none found
        messages = outputs.get('messages', []) if outputs else []
        ai_messages = [msg for msg in messages if isinstance(msg, AIMessage)]

        # if AI messages exist, return just the content string
        if ai_messages:
            return {'content': ai_messages[-1].content}

        # fallback: return all messages or empty list
        return {'messages': messages}
    except Exception as e:
        # in case of exception upload file and end node logging
        try:
            logs_uri = logger.upload_and_cleanup()
        except (NameError, AttributeError):
            logs_uri = None  # logger not initialized yet

        # return error information back to the FastAPI
        payload = {
            'type': 'GraphError',
            'code': 'NODE_EXCEPTION',
            'message': str(e),  # contains error message a node raised
            'trace_id': graph_state.input_state.run_id,
            'logs_uri': logs_uri,
        }
        # raise a structured error, caught in the result backend (Redis)
        # error can be accessed by task id in info field of the result
        raise RuntimeError(dumps(payload)) from e
    finally:
        # upload log file to S3 and cleanup local file
        # only cleanup if not already done in exception handler
        if logs_uri is None:
            try:
                logger.upload_and_cleanup()
            except Exception as cleanup_err:
                logging.exception(f'Failed to upload logs: {cleanup_err}')
        # terminate repl subprocess and clean up resources
        if python_repl_instance is not None:
            try:
                python_repl_instance.cleanup()
            except Exception as cleanup_err:
                logging.exception(f'Failed to cleanup REPL: {cleanup_err}')
