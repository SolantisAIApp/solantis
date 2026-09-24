import logging
import time
from typing import Any, cast

from langchain_core.runnables import RunnableConfig

from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.constants import TTL_SECONDS
from solantis_mvp.worker.graph.full_dataset_graph.build_graph import (
    build_full_dataset_graph,
)
from solantis_mvp.worker.helpers.llm_cost import (
    log_run_costs,
    start_cost_recording,
)
from solantis_mvp.worker.helpers.run_node_logger import RunLogger
from solantis_mvp.worker.schemas.state import (
    FullDatasetGraphState,
    RunCfg,
)


def stream_full_dataset_graph(
    graph_state: FullDatasetGraphState,
) -> dict[str, Any]:
    """Run the compiled full-dataset graph once, return the final response.

    Args:
        graph_state: FullDatasetGraphState pre-built by the Celery task
            with target/source URIs, sample_plan, sample_notebooks,
            run_id, user_id.

    Returns:
        {'final_response': <FullRunResult dict>, 'run_id': <str>}
        On error during streaming: re-raised as RuntimeError after log upload.
    """
    if graph_state.run_id is None or graph_state.user_id is None:
        raise ValueError(
            'run_id and user_id required on FullDatasetGraphState '
            'before streaming the full-dataset graph'
        )

    # convert to plain dict for graph.stream() — LangGraph expects the
    # input state as a dict and rebuilds the Pydantic model internally
    state = graph_state.model_dump()

    redis_settings = RedisSettings(
        redis_url=app_settings.redis_checkpoint_url,
        ttl_seconds=TTL_SECONDS,
    )
    graph = build_full_dataset_graph(redis_settings)

    # namespace the thread_id so sample and full runs with the same
    # logical run_id don't collide in the checkpointer (different state
    # schemas would otherwise clash)
    run_cfg = RunCfg(thread_id=f'full:{graph_state.run_id}')
    cfg = cast(
        RunnableConfig,
        {
            'configurable': run_cfg.model_dump(),
            # bumped above the default 25 to accommodate the pipeline
            # builder subgraph's internal loops
            'recursion_limit': 200,
        },
    )
    logger = RunLogger(
        run_id=graph_state.run_id,
        logs_bucket=app_settings.aws_logs_bucket,
        user_id=graph_state.user_id,
        graph_mode=graph_state.graph_mode,
    )
    outputs = None
    logs_uri = None
    # record the run's LLM and web costs for the cost table logged at the end
    start_cost_recording()
    started = time.monotonic()
    try:
        for mode, event in graph.stream(
            input=state,
            config=cfg,
            stream_mode=['values', 'debug'],
        ):
            if mode == 'debug':
                logger.debug(event)
            if mode == 'values':
                outputs = event
                logger.values(outputs)

        final_response = outputs.get('final_response') if outputs else None

        if final_response:
            return {
                'final_response': final_response.model_dump()
                if hasattr(final_response, 'model_dump')
                else final_response,
                'run_id': graph_state.run_id,
            }

        # defensive fallback — graph_output_handler should always set one
        return {'run_id': graph_state.run_id}
    except Exception as e:
        try:
            logs_uri = logger.upload_and_cleanup()
        except (NameError, AttributeError):
            logs_uri = None
        raise RuntimeError(str(e)) from e
    finally:
        # log the run's cost table, also for a failed run
        try:
            log_run_costs(
                graph_state.run_id,
                time.monotonic() - started,
            )
        except Exception as cost_err:
            logging.exception(f'Failed to log run costs: {cost_err}')
        # only cleanup if not already done in the exception handler
        if logs_uri is None:
            try:
                logger.upload_and_cleanup()
            except Exception as cleanup_err:
                logging.exception(f'Failed to upload logs: {cleanup_err}')
