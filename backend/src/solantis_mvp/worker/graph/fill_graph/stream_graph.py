import logging
import time
from typing import Any

from langchain_core.runnables import RunnableConfig

from solantis_mvp.config import Settings
from solantis_mvp.helpers.file_storage import delete_run_tmp_folder
from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.constants import TTL_SECONDS
from solantis_mvp.worker.graph.fill_graph.build_graph import (
    build_fill_graph,
)
from solantis_mvp.worker.helpers.llm_cost import (
    log_run_costs,
    start_cost_recording,
)
from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    InputState,
)

log = logging.getLogger('solantis.graph')
# the shared settings, for APP_VERSION
settings = Settings()  # type: ignore[call-arg]


def stream_fill_graph(
    input_state: InputState,
) -> dict[str, Any]:
    """Build FillGraphState, run the compiled graph once, return result.

    Possible outcomes:
    1. Happy path — graph_output_handler populated `final_response` from a
       successful recovery. Returned dict has the serialized
       RunResult and the run_id.
    2. Subgraph error — graph_output_handler builds an error
       RunResult from `state.error` with user-facing message.
       Same return shape as (1).
    3. No final_response on state — should not happen in practice because
       graph_output_handler always writes one. Returns just run_id as a
       last-resort fallback.
    5. Exception during graph.stream — re-raised as RuntimeError.
       FastAPI catches it and returns 500.
    """
    graph_state = FillGraphState(input_state=input_state)
    state = graph_state.model_dump()

    redis_settings = RedisSettings(
        redis_url=app_settings.redis_checkpoint_url,
        ttl_seconds=TTL_SECONDS,
    )
    graph = build_fill_graph(redis_settings)

    cfg: RunnableConfig = {
        # the checkpointer keys the run's state by thread_id
        'configurable': {'thread_id': graph_state.input_state.run_id},
        # bumped to 200 to accommodate the pipeline builder subgraph's
        # internal loops
        'recursion_limit': 200,
    }
    outputs = None
    log.info(
        '🚀 [run] start run_id=%s app_version=%s',
        graph_state.input_state.run_id,
        settings.app_version,
    )
    # record the run's LLM and web costs for the cost table logged at the end
    start_cost_recording()
    started = time.monotonic()
    try:
        # TODO: #550 adds a stream mode here that publishes progress events
        # (GraphEvent) to the UI while the run is going
        for event in graph.stream(
            input=state,
            config=cfg,
            stream_mode='values',
        ):
            # the state after each step; the last one is the end state
            outputs = event

        final_response = outputs.get('final_response') if outputs else None

        # outcomes 1, 2, 3: graph_output_handler set final_response on state
        if final_response:
            return {
                'final_response': final_response.model_dump()
                if hasattr(final_response, 'model_dump')
                else final_response,
                'run_id': graph_state.input_state.run_id,
            }

        # outcome 4: defensive fallback, no final_response on state
        return {'run_id': graph_state.input_state.run_id}
    except Exception as e:
        # outcome 5: exception during streaming — re-raise
        raise RuntimeError(str(e)) from e
    finally:
        # log the run's cost table, also for a failed run
        try:
            log_run_costs(
                graph_state.input_state.run_id,
                time.monotonic() - started,
            )
        except Exception as cost_err:
            logging.exception(f'Failed to log run costs: {cost_err}')
        # delete the run's local files, also for a failed run; everything
        # the user gets is in S3 by now
        try:
            delete_run_tmp_folder(
                user_id=graph_state.input_state.user_id,
                run_id=graph_state.input_state.run_id,
            )
        except Exception as delete_err:
            logging.exception(f'Failed to delete run folder: {delete_err}')
