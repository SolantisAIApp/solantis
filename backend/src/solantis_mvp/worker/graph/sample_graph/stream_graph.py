import logging
from typing import Any, Optional, cast

from langchain_core.runnables import RunnableConfig

from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.constants import MISSING_VALUE_MARKERS, TTL_SECONDS
from solantis_mvp.worker.graph.sample_graph.build_graph import (
    build_sample_graph,
)
from solantis_mvp.worker.helpers.run_node_logger import RunLogger
from solantis_mvp.worker.schemas.context import ContextSchema
from solantis_mvp.worker.schemas.state import (
    InputState,
    RunCfg,
    SampleGraphState,
)


def stream_sample_graph(
    input_state: InputState,
    *,
    ctx: Optional[ContextSchema] = None,
    run_cfg: Optional[RunCfg] = None,
) -> dict[str, Any]:
    """Build SampleGraphState, run the compiled graph once, return result.

    Possible outcomes:
    1. Happy path — graph_output_handler populated `final_response` from a
       successful imputation. Returned dict has the serialized FinalResponse
       and the run_id.
    2. Stub passthrough — imputation core subgraph is still a stub, so
       graph_output_handler emits a placeholder FinalResponse with just
       `text_summary_md`. Same return shape as (1).
    3. Subgraph error — graph_output_handler builds an error FinalResponse
       from `state.error`. Same return shape. (Not yet wired; the routing
       branch exists but no node currently produces a GraphError.)
    4. No final_response on state — should not happen in practice because
       graph_output_handler always writes one. Returns just run_id as a
       last-resort fallback.
    5. Exception during graph.stream — logs are uploaded, exception is
       re-raised as RuntimeError. FastAPI catches it and returns 500.
    """
    if ctx is None:
        ctx = ContextSchema(missing_value_markers=MISSING_VALUE_MARKERS)

    graph_state = SampleGraphState(input_state=input_state)
    state = graph_state.model_dump()

    redis_settings = RedisSettings(
        redis_url=app_settings.redis_checkpoint_url,
        ttl_seconds=TTL_SECONDS,
    )
    graph = build_sample_graph(redis_settings)

    if run_cfg is None:
        run_cfg = RunCfg(
            thread_id=graph_state.input_state.run_id,
            # NOTE: this doesn't show up in Redis namespace, there is not much
            # documentation on it, when there's time investigate further.
            checkpoint_ns=f'true-impute-graph-{app_settings.app_env.value}',
        )
    cfg = cast(
        RunnableConfig,
        {
            'configurable': run_cfg.model_dump(),
            # bumped to 200 to accommodate the imputation core subgraph's
            # internal loops
            'recursion_limit': 200,
        },
    )
    logger = RunLogger(
        run_id=graph_state.input_state.run_id,
        logs_bucket=app_settings.aws_logs_bucket,
        user_id=graph_state.input_state.user_id,
    )
    outputs = None
    logs_uri = None
    try:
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

        final_response = outputs.get('final_response') if outputs else None

        # outcomes 1, 2, 3: graph_output_handler set final_response on state
        if final_response:
            result = {
                'final_response': final_response.model_dump()
                if hasattr(final_response, 'model_dump')
                else final_response,
                'run_id': graph_state.input_state.run_id,
            }
            # TODO: Debug only — remove before merging
            plan = outputs.get('plan') if outputs else None
            if plan:
                result['plan'] = (
                    plan.model_dump() if hasattr(plan, 'model_dump') else plan
                )
            step_statuses = outputs.get('step_statuses') if outputs else None
            if step_statuses:
                result['step_statuses'] = [
                    step.model_dump() if hasattr(step, 'model_dump') else step
                    for step in step_statuses
                ]
            # TODO: Debug log end
            return result

        # outcome 4: defensive fallback, no final_response on state
        return {'run_id': graph_state.input_state.run_id}
    except Exception as e:
        # outcome 5: exception during streaming — upload logs and re-raise
        try:
            logs_uri = logger.upload_and_cleanup()
        except (NameError, AttributeError):
            logs_uri = None
        raise RuntimeError(str(e)) from e
    finally:
        # only cleanup if not already done in the exception handler
        if logs_uri is None:
            try:
                logger.upload_and_cleanup()
            except Exception as cleanup_err:
                logging.exception(f'Failed to upload logs: {cleanup_err}')
