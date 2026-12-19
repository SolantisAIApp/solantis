import logging
import threading
import time
from pathlib import Path
from typing import Any, Optional

import redis
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot
from langsmith import uuid7
from langsmith.utils import tracing_is_enabled

from solantis_mvp.config import Settings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.helpers.file_storage import (
    delete_expired_run_tmp_folders,
    delete_run_tmp_folder,
    download_s3_uri_to_tmp,
    download_target_dataset_to_tmp_parquet,
)
from solantis_mvp.redis import paused_runs
from solantis_mvp.schemas.graph_response import GraphResponse, HumanGatePayload
from solantis_mvp.worker.config import checkpoint_redis_settings
from solantis_mvp.worker.config import settings as worker_settings
from solantis_mvp.worker.constants import TARGET_INTERNAL_HANDLE
from solantis_mvp.worker.graph.fill_graph.build_graph import (
    build_fill_graph,
)
from solantis_mvp.worker.helpers.cost_and_runtime import (
    RunCosts,
    RunUsage,
    delete_run_costs,
    load_run_costs,
    log_run_usage,
    save_run_costs,
    start_cost_recording,
    stop_cost_recording,
    summarize_run_usage,
)
from solantis_mvp.worker.helpers.run_alerts import (
    find_alert_reasons,
    send_run_alert,
)
from solantis_mvp.worker.helpers.run_records import (
    choose_trace_scores,
    save_run_usage,
    send_trace_scores,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.state import (
    FillGraphState,
    InputState,
)

log = logging.getLogger('solantis.graph')
# the shared settings, for APP_VERSION and the broker Redis
settings = Settings()  # type: ignore[call-arg]

# wait before the one retry of a failed paused-run marker write, long
# enough for a short Redis connection drop to pass
PAUSED_RUN_MARKER_RETRY_SECONDS = 1


def write_paused_run_marker(
    run_id: str, user_id: str, interrupt_id: str
) -> None:
    """Mark a run as paused at a gate, so the API accepts a reply to it.

    Tries once more after PAUSED_RUN_MARKER_RETRY_SECONDS when the first
    write fails.

    Args:
        run_id: The paused run's id.
        user_id: The user the run belongs to.
        interrupt_id: The id of the gate the run waits at, e.g.
            '{run_id}:plan_approval:1'.

    Returns:
        None.

    Raises:
        redis.RedisError: If the second write fails too; without the
            paused-run marker the API rejects every reply, so the run
            can't go on.
    """
    # the Redis key of this run's paused-run marker, e.g.
    # 'prod:paused_run:{run_id}'
    key = paused_runs.build_key(settings.app_env.value, run_id)
    try:
        # save the marker under that key on the broker Redis, e.g.
        # {'user_id': '{user_id}', 'interrupt_id': '{run_id}:plan_approval:1'}
        paused_runs.write(
            settings.broker_redis_settings,
            key,
            user_id,
            interrupt_id,
            TTL_SECONDS,
        )
        return
    except redis.RedisError as first_err:
        log.warning(
            '⚠️ [run] paused-run marker not saved, retrying run_id=%s error=%s',
            run_id,
            first_err,
        )
    # retry once, since a short Redis connection drop is often over a
    # second later and without the marker the user can't approve the plan
    time.sleep(PAUSED_RUN_MARKER_RETRY_SECONDS)
    try:
        paused_runs.write(
            settings.broker_redis_settings,
            key,
            user_id,
            interrupt_id,
            TTL_SECONDS,
        )
    # a retry that fails too means Redis is likely down, not just a short
    # drop, so raise here rather than keep retrying
    except redis.RedisError as second_err:
        log.error(
            '❌ [run] paused-run marker not saved, run failed run_id=%s '
            'error=%s',
            run_id,
            second_err,
        )
        raise


def read_gate_payload(snapshot: StateSnapshot) -> HumanGatePayload:
    """Read the graph's question to the user from a run's state snapshot.

    A gate node pauses the run by passing a HumanGatePayload to
    interrupt(). The snapshot keeps it in snapshot.interrupts until the
    user replies. This reads that question, not the reply.

    Args:
        snapshot: The run's state snapshot, from graph.get_state(), with
            one waiting interrupt, e.g. snapshot.interrupts ==
            ({'value': {'gate_kind': 'plan_approval', ...}, 'id': '86..'},).

    Returns:
        The validated HumanGatePayload, e.g. HumanGatePayload(gate_kind=
        'plan_approval', interrupt_id='{run_id}:plan_approval:1',
        message='...', fields=[...], data={...}).

    Raises:
        ValidationError: If the payload is not a valid HumanGatePayload.
    """
    # the graph pauses at one gate at a time, so there is one interrupt
    first_interrupt = snapshot.interrupts[0]
    # our Redis checkpointer rebuilds each interrupt from Redis as a dict
    if isinstance(first_interrupt, dict):
        payload = first_interrupt['value']
    # LangGraph's own type is the Interrupt object, which the in-memory
    # checkpointer returns, and a later Redis checkpointer version might
    else:
        payload = first_interrupt.value
    return HumanGatePayload.model_validate(payload)


def build_graph_and_config(
    run_id: str, run_name: str
) -> tuple[CompiledStateGraph, RunnableConfig]:
    """Build the fill graph and the config that keys a run's saved state.

    Args:
        run_id: The run's id; the checkpointer saves and loads the run's
            state under it.
        run_name: The name of this part of the run in the trace, e.g.
            'Solantis planning'.

    Returns:
        The compiled graph and its config, e.g. (graph, {'configurable':
        {'thread_id': '{run_id}'}, 'recursion_limit': 200}).
    """
    # compile the graph with the Redis checkpointer that saves each run's
    # state; built once per worker process, later calls reuse it
    graph = build_fill_graph(checkpoint_redis_settings)

    # the worker settings hold one field per prompt, read from its
    # *_PROMPT_VERSION env var, e.g. planner_system_prompt_version='13';
    # these are the versions the nodes load their prompts by
    prompt_versions = worker_settings.prompt_versions

    cfg: RunnableConfig = {
        # the checkpointer keys the run's state by thread_id
        'configurable': {'thread_id': run_id},
        # the LangSmith trace's id, set here so scores can be sent to it
        'run_id': uuid7(),
        # bumped to 200 to accommodate the pipeline builder subgraph's
        # internal loops
        'recursion_limit': 200,
        # metadata for tracing
        'run_name': run_name,
        'metadata': {
            'app_version': settings.app_version,
            **prompt_versions,
        },
        'tags': [f'v{settings.app_version}'],
    }
    return graph, cfg


def stream_run(
    graph: CompiledStateGraph,
    graph_input: Any,
    cfg: RunnableConfig,
    run_id: str,
    user_id: str,
    costs: Optional[RunCosts],
) -> dict[str, Any]:
    """Stream one invocation of a run until it pauses at a gate or ends.

    Possible outcomes:
    1. Paused at a gate — a gate node passed its question to interrupt().
       Returned GraphResponse has the gate payload and the run_id. The run
       keeps its files for the resume.
    2. Happy path — graph_output_handler populated `final_response` from a
       successful recovery. Returned GraphResponse has the RunResult and
       the run_id.
    3. Subgraph error — graph_output_handler builds an error
       RunResult from `state.error` with user-facing message.
       Same return shape as (2).
    4. No final_response on state — should not happen in practice because
       graph_output_handler always writes one. Raises, so the Celery task
       fails.
    5. Exception during graph.stream — re-raised as RuntimeError, so the
       Celery task fails.

    Args:
        graph: The compiled graph, from build_graph_and_config().
        graph_input: The initial state for a new run, or
            Command(resume=reply) to continue a paused one.
        cfg: The run's config, from build_graph_and_config().
        run_id: The run's id, e.g. '{run_id}'.
        user_id: The user the run belongs to; names the run folder.
        costs: The cost totals this invocation adds to, RunCosts() for a
            new run or the totals saved at the last pause. It is None only
            on a resume whose saved totals are missing, which should never
            happen, and then nothing is recorded.

    Returns:
        The GraphResponse as JSON, {'run_id': ..., 'gate': {...},
        'final_response': None} when paused or {'run_id': ..., 'gate': None,
        'final_response': {...}} when ended.
    """
    outputs = None
    # set once the run pauses at a gate, so the run keeps its files
    paused = False
    # this invocation's LangSmith trace; None without tracing
    trace_id = (
        str(cfg['run_id'])
        if tracing_is_enabled() and cfg.get('run_id')
        else None
    )
    # everything until plan review is planning
    is_planning = costs is not None and costs.planning_usage is None
    # record the run's LLM and web costs for the cost table logged at the end
    if costs is not None:
        start_cost_recording(costs)
        if is_planning:
            costs.planning_trace_id = trace_id
        else:
            costs.execution_trace_id = trace_id
    # the run's usage and the exception this invocation ended with, if any,
    # for the alert at the end
    usage: Optional[RunUsage] = None
    run_error: Optional[BaseException] = None
    started = time.monotonic()
    try:
        # TODO: #550 adds a stream mode here that publishes progress events
        # (GraphEvent) to the UI while the run is going
        for event in graph.stream(
            input=graph_input,
            config=cfg,
            stream_mode='values',
        ):
            # the state after each step; the last one is the end state
            outputs = event

        # the stream also ends when a gate node pauses the run; the run's
        # state snapshot holds an interrupt only then
        snapshot = graph.get_state(cfg)

        # outcome 1: paused at a gate, the graph's question goes to the user
        if snapshot.interrupts:
            gate = read_gate_payload(snapshot)
            # mark the run as paused in Redis, so the API can check that a
            # user's reply matches this paused run
            write_paused_run_marker(run_id, user_id, gate.interrupt_id)
            paused = True
            log.info(
                '🚀 [run] paused run_id=%s gate=%s',
                run_id,
                gate.interrupt_id,
            )
            # the task result carries the graph's question to the user; the
            # run waits for the reply
            return GraphResponse(run_id=run_id, gate=gate).model_dump(
                mode='json'
            )

        final_response = outputs.get('final_response') if outputs else None

        # outcomes 2, 3: graph_output_handler set final_response on state
        if final_response:
            # the task result carries the run's result or its error to the
            # user; the run has ended
            return GraphResponse(
                run_id=run_id, final_response=final_response
            ).model_dump(mode='json')

        # outcome 4: no final_response on state, so there is nothing the
        # frontend could show
        raise RuntimeError(f'run {run_id} ended without a final_response')
    except Exception as e:
        # outcome 5: exception during streaming, also when Celery stops the
        # task at its soft time limit — re-raise
        run_error = e
        raise RuntimeError(str(e)) from e
    finally:
        # how long this invocation ran, in seconds
        runtime_seconds = time.monotonic() - started
        # the run's usage so far, also for a failed run. A paused run's is its
        # planning, saved with the totals so the run's end can split planning
        # from execution
        try:
            usage = summarize_run_usage(runtime_seconds, at_pause=paused)
            if usage is not None and costs is not None:
                if paused:
                    save_run_costs(run_id, usage)
                else:
                    log_run_usage(run_id, usage)
                # saves run_usage.json at plan review and again at the end, so
                # a run that was abandoned at plan review gets the planning
                # cost and time metrics as well
                save_run_usage(
                    user_id, run_id, usage, costs, run_ended=not paused
                )
                if trace_id is not None:
                    scores = choose_trace_scores(
                        usage, is_planning, run_ended=not paused
                    )
                    # in its own thread, so the user never waits for LangSmith
                    threading.Thread(
                        target=send_trace_scores,
                        args=(trace_id, scores),
                        daemon=True,
                    ).start()
        except Exception as cost_err:
            logging.exception(f'Failed to save the run usage: {cost_err}')
        # an alert when this part of the run failed, was stopped, cost or
        # took too much; also without usage, so a failed run always alerts
        try:
            reasons = find_alert_reasons(
                is_planning=is_planning,
                part_seconds=runtime_seconds,
                cost_usd=None if usage is None else usage.cost_usd,
                end_state=outputs,
                error=run_error,
            )
            if reasons:
                trace_ids = {
                    'planning': costs.planning_trace_id if costs else None,
                    'filling': costs.execution_trace_id if costs else None,
                }
                # in its own thread, so the user never waits for Slack
                threading.Thread(
                    target=send_run_alert,
                    args=(run_id, reasons, usage, trace_ids),
                    daemon=True,
                ).start()
        except Exception as alert_err:
            logging.exception(f'Failed to send the run alert: {alert_err}')
        # a paused run goes on after the user's reply, so its files are kept;
        # an ended run's files and cost totals are deleted
        if not paused:
            delete_run_costs(run_id)
            # delete the run's local files, also for a failed run; the run
            # has ended and the user got its response, so nothing reads
            # them anymore
            try:
                delete_run_tmp_folder(user_id=user_id, run_id=run_id)
            except Exception as delete_err:
                logging.exception(f'Failed to delete run folder: {delete_err}')
        # clear the totals, so the next task in this thread starts clean
        stop_cost_recording()


def stream_fill_graph(
    input_state: InputState,
) -> dict[str, Any]:
    """Start a run of the fill graph and stream it until it pauses or ends.

    Args:
        input_state: The run's input, e.g. its run_id, user_id and the S3
            URIs of the uploaded target and sources.

    Returns:
        The GraphResponse as JSON from stream_run(), with the gate set when
        the run pauses at the plan approval gate, or the final_response set
        when it ends before, e.g. for a dataset without missing values.
    """
    # delete the folders of paused runs nobody resumed
    try:
        delete_expired_run_tmp_folders(TTL_SECONDS)
    except Exception:
        log.exception('Failed to delete expired run folders')

    graph_state = FillGraphState(input_state=input_state)
    run_id = graph_state.input_state.run_id
    # a new run plans and pauses at plan review, so its trace is the planning
    graph, cfg = build_graph_and_config(run_id, 'Solantis planning')
    log.info(
        '🚀 [run] start run_id=%s app_version=%s',
        run_id,
        settings.app_version,
    )
    return stream_run(
        graph=graph,
        graph_input=graph_state.model_dump(),
        cfg=cfg,
        run_id=run_id,
        user_id=graph_state.input_state.user_id,
        # a new run starts with empty cost totals
        costs=RunCosts(),
    )


def download_missing_run_files(snapshot_values: dict[str, Any]) -> list[str]:
    """Download the local files a paused run reads after it resumes.

    The run folder is gone when the resume runs on another worker than the
    pause, e.g. after a scale-down, a deploy or a crash. Every file the run
    reads locally has a copy in S3, so only the missing ones are downloaded.

    Args:
        snapshot_values: The run's saved state, from graph.get_state(), e.g.
            {'input_state': InputState, 'local_raw_dataset_uri':
            '/tmp/solantis_mvp/{user_id}/{run_id}/target/raw_target.parquet',
            'target_dataset_uri': '...', 'target_s3_uri': 's3://...',
            'sources_metadata': [SourceMetadata, ...], ...}.

    Returns:
        The local paths it downloaded, e.g. [] when nothing was missing.
    """
    input_state = InputState.model_validate(snapshot_values['input_state'])
    downloaded = []

    # the raw upload as parquet; downloaded and converted the same way the
    # run's first node did, so the file is the same
    raw_target_path = snapshot_values.get('local_raw_dataset_uri')
    if raw_target_path and not Path(raw_target_path).exists():
        download_target_dataset_to_tmp_parquet(
            user_id=input_state.user_id,
            run_id=input_state.run_id,
            s3_uri=input_state.target_uri,
        )
        downloaded.append(raw_target_path)

    # the prepared target every later node reads
    prepared_target_path = snapshot_values.get('target_dataset_uri')
    prepared_target_s3_uri = snapshot_values.get('target_s3_uri')
    if (
        prepared_target_path
        and prepared_target_s3_uri
        and not Path(prepared_target_path).exists()
    ):
        download_s3_uri_to_tmp(prepared_target_s3_uri, prepared_target_path)
        downloaded.append(prepared_target_path)

    # the user's sources; the target's own entry points to the raw target
    for source_values in snapshot_values.get('sources_metadata') or []:
        source = SourceMetadata.model_validate(source_values)
        if source.source_handle == TARGET_INTERNAL_HANDLE:
            continue
        # load_null_profiler sets s3_uri for every uploaded source
        if source.s3_uri and not Path(source.uri).exists():
            download_s3_uri_to_tmp(source.s3_uri, source.uri)
            downloaded.append(source.uri)

    if downloaded:
        log.warning(
            '⚠️ [run] run files were missing on resume, downloaded them '
            'again run_id=%s files=%s',
            input_state.run_id,
            downloaded,
        )
    return downloaded


def stream_resumed_run(reply: dict[str, Any]) -> dict[str, Any]:
    """Continue a run paused at a gate with the user's reply.

    Args:
        reply: The user's GateReply as a dict, e.g. {'run_id': '{run_id}',
            'interrupt_id': '{run_id}:plan_approval:1',
            'values': {'decision': 'approve'}}.

    Returns:
        The GraphResponse as JSON from stream_run(), with the gate set when
        the run pauses at another gate, or the final_response set when it
        ends.

    Raises:
        RuntimeError: If the run is not paused at a gate, e.g. it ended or
            its saved state expired after TTL_SECONDS.
    """
    # the user's reply carries the run_id; the API already checked that it
    # names the paused run this reply answers
    run_id = reply['run_id']
    # get the compiled graph, which holds no run data, and the config that
    # points it to this run's saved state in Redis
    # a resumed run runs the approved plan, so its trace is the execution
    graph, cfg = build_graph_and_config(run_id, 'Solantis execution')
    # load the run's state snapshot; it holds an interrupt only while the
    # run waits at a gate
    snapshot = graph.get_state(cfg)
    if not snapshot.interrupts:
        raise RuntimeError(
            f'run {run_id} is not paused at a gate; it ended or its saved '
            'state expired'
        )
    # the run's saved input names whose run this is, and its user_id names
    # the run folder
    input_state = InputState.model_validate(snapshot.values['input_state'])
    # download the graph's files from S3 to the local tmp folder, only the
    # missing ones; missing when the resume runs on a new or other worker,
    # e.g. after a scale-down, a deploy or a crash
    download_missing_run_files(snapshot.values)
    log.info(
        '🚀 [run] resume run_id=%s app_version=%s',
        run_id,
        settings.app_version,
    )
    # the cost totals saved at the last pause
    costs = load_run_costs(run_id)
    # missing totals should never happen; without them a table would cover
    # only the resumed part, so none is logged
    if costs is None:
        log.warning(
            '💰 cost table skipped for run=%s: the cost totals saved at '
            'its last pause are missing',
            run_id,
        )
    return stream_run(
        graph=graph,
        # continue the paused run instead of starting a new one; LangGraph
        # runs the gate node again and its interrupt() returns this reply
        graph_input=Command(resume=reply),
        cfg=cfg,
        run_id=run_id,
        # names the run folder, which is deleted once the run ends
        user_id=input_state.user_id,
        costs=costs,
    )
