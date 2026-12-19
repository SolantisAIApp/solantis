"""Save what a run did, for the evals, and send its scores to LangSmith."""

import logging
from collections.abc import Sequence
from typing import Any, Literal, Optional
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from langsmith import Client, trace
from langsmith.address import address_from_env
from langsmith.run_trees import get_cached_client
from langsmith.schemas import TracerSession
from langsmith.utils import tracing_is_enabled
from pydantic import BaseModel, TypeAdapter

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.constants import (
    SAMPLING_CELL_THRESHOLD,
    SOURCELESS_HANDLES,
)
from solantis_mvp.worker.helpers.cost_and_runtime import (
    NodeCosts,
    RunCosts,
    RunUsage,
)
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import Step, find_step_check
from solantis_mvp.worker.schemas.run_complexity import (
    DatasetComplexity,
    PlanComplexity,
    RunComplexity,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata

log = logging.getLogger('solantis.graph')

# short timeouts and one retry, so a slow S3 cannot hold up a run for long
s3 = boto3.client(
    's3',
    config=Config(
        connect_timeout=5, read_timeout=5, retries={'total_max_attempts': 2}
    ),
)

ToolCallStatus = Literal[
    # the tool ran and returned a result
    'ran',
    # the tool ran and raised an error, which ended the planning
    'failed',
    # the call was over its tool's limit, came in the last turns, or came in
    # the same reply as the accepted plan or after a failed call
    'blocked',
    # a submitted plan that broke a rule, and the one that was accepted
    'rejected_plan',
    'accepted_plan',
    # the plan asked for after the last allowed turn
    'forced_plan',
    'unknown_tool',
    # the arguments were not valid JSON
    'unreadable',
]


class ToolCallRecord(BaseModel):
    """One tool call of an agent and what the agent got back."""

    # 1 for the agent's first call, across all its turns
    position: int
    # the LLM reply the call came from, 1 for the first
    turn: int
    name: str
    # as the LLM wrote them; the raw text when it is not valid JSON
    arguments: dict[str, Any] | str
    status: ToolCallStatus
    # the text the agent got back, or the error of a failed call
    result: str = ''
    # what our code added to the result, e.g. that it was the last call
    # allowed; kept apart so equal results stay equal
    notice: str = ''
    seconds: float = 0.0


class RunUsageRecord(RunUsage):
    """A run's cost and time, with what is needed to compare it later."""

    run_id: str
    app_version: str
    # e.g. {"planner_system_prompt_version": "13"}
    prompt_versions: dict[str, str]
    # False while the run waits at plan review
    run_ended: bool
    # the ids of the run's LangSmith traces; None without tracing
    planning_trace_id: Optional[str]
    execution_trace_id: Optional[str]
    # the tokens of all LLM calls; input tokens include the cached ones
    input_tokens: int
    output_tokens: int
    # LLM calls whose tokens could not be read
    unmeasured_calls: int
    nodes: dict[str, NodeCosts]
    # TODO: make it required once the planner evals plan's tests are done;
    # optional until then, so files saved before it existed still load
    complexity: Optional[RunComplexity] = None


def measure_run_complexity(
    missing_value_report: MissingValueReport,
    sources_metadata: list[SourceMetadata],
    steps: Sequence[Step],
    plan_context: Optional[dict],
) -> RunComplexity:
    """Measure how complex a run's dataset and its plan are.

    Args:
        missing_value_report: The dataset's missing cells per column.
        sources_metadata: The source files the user provided.
        steps: The plan's steps.
        plan_context: The planner's context, with the records of the step
            checks; None when planning had no missing values to check.

    Returns:
        The dataset's columns to fill, missing cells, sources and whether
        the planner sees sample rows, and the plan's strategies, dependent
        steps and web requests.
    """
    report = missing_value_report
    strategies: list[str] = sorted({step.strategy for step in steps})
    # each web lookup step sends the requests its current check counted; a
    # step of a forced plan without a passing check, or a check saved before
    # the count existed (a run paused across a deploy), counts none
    web_requests = 0
    for step in steps:
        check = find_step_check(step, plan_context)
        if step.strategy == 'web_lookup' and check is not None:
            web_requests += check.get('web_requests', 0)
    complexity = RunComplexity(
        dataset=DatasetComplexity(
            columns_to_fill=len(report.columns),
            missing_cells=report.null_count,
            # the list also holds the target itself, which no user uploaded
            sources=sum(
                1
                for source in sources_metadata
                if source.source_handle not in SOURCELESS_HANDLES
            ),
            above_sampling_threshold=(
                report.n_rows * report.n_cols > SAMPLING_CELL_THRESHOLD
            ),
        ),
        plan=PlanComplexity(
            fill_strategies=strategies,
            needs_web='web_lookup' in strategies,
            dependent_steps=sum(1 for step in steps if step.depends_on),
            web_requests=web_requests,
        ),
    )
    return complexity


def record_tool_call(
    tool_calls: list[ToolCallRecord],
    turn: int,
    name: str,
    arguments: dict[str, Any] | str,
    status: ToolCallStatus,
    result: str = '',
    notice: str = '',
    seconds: float = 0.0,
) -> None:
    """Add one tool call to an agent's list of calls.

    LangSmith records a tool call by itself only when the tool runs, so a
    call that ran no tool is added to the trace here.

    Args:
        tool_calls: The agent's calls so far; the call is added to it.
        turn: The number of the LLM reply the call came from, 1 for the
            first.
        name: The tool's name, e.g. 'explore_target_rows'.
        arguments: The arguments as the LLM wrote them.
        status: What happened to the call, e.g. 'blocked'.
        result: The text the agent got back, without the notice.
        notice: What our code added to the result.
        seconds: How long the tool ran.

    Returns:
        None.
    """
    tool_calls.append(
        ToolCallRecord(
            position=len(tool_calls) + 1,
            turn=turn,
            name=name,
            arguments=arguments,
            status=status,
            result=result,
            notice=notice,
            seconds=seconds,
        )
    )
    if status in ('ran', 'failed') or not tracing_is_enabled():
        return
    inputs = (
        arguments if isinstance(arguments, dict) else {'arguments': arguments}
    )
    with trace(
        name, run_type='tool', inputs=inputs, metadata={'status': status}
    ) as trace_entry:
        trace_entry.end(outputs={'output': result})


def locate_run_file(
    user_id: str, run_id: str, file_name: str
) -> tuple[str, str]:
    """Find where one of a run's files for the evals is kept in S3.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        file_name: The file's name, e.g. 'plan.json'.

    Returns:
        The bucket and the key, e.g. ('solantis-dev-evals-...',
        'offline/runs/{user_id}/{run_id}/plan.json').
    """
    # all runs of one user sit in one folder, so a user's data can be
    # deleted in one go
    folder = urlparse(
        f'{settings.eval_storage_uri.rstrip("/")}/{user_id}/{run_id}'
    )
    location = (folder.netloc, f'{folder.path.lstrip("/")}/{file_name}')
    return location


def save_run_record(
    user_id: str, run_id: str, file_name: str, content: Any
) -> None:
    """Save one JSON file about a run for the evals.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        file_name: The file's name, e.g. 'plan.json'.
        content: A typed model, or a list of them.

    Returns:
        None; nothing is saved without the setting, and a failure is only
        logged, since a missing file must never fail a run.
    """
    if not settings.eval_storage_uri:
        return
    try:
        # saved in S3 as {EVAL_STORAGE_URI}/{user_id}/{run_id}/{file_name},
        # since LangSmith doesn't natively trace all the data the evals need
        bucket, key = locate_run_file(user_id, run_id, file_name)
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=TypeAdapter(type(content)).dump_json(content, indent=2),
            ContentType='application/json',
        )
    except Exception as error:
        log.warning(
            '⚠️ [run_records] %s not saved for the evals run_id=%s error=%r',
            file_name,
            run_id,
            error,
        )


def save_run_usage(
    user_id: str,
    run_id: str,
    usage: RunUsage,
    costs: RunCosts,
    run_ended: bool,
) -> None:
    """Save a run's cost and time for the evals.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        usage: The run's cost and time so far.
        costs: The run's cost totals per node and its trace ids.
        run_ended: False when the run only paused for plan review.

    Returns:
        None.
    """
    if not settings.eval_storage_uri:
        return
    nodes = costs.nodes.values()
    # {EVAL_STORAGE_URI}/{user_id}/{run_id}/run_usage.json in S3: the evals
    # read the run's cost, time and tokens from it, and which app and prompt
    # versions produced them
    save_run_record(
        user_id,
        run_id,
        'run_usage.json',
        RunUsageRecord(
            **usage.model_dump(),
            run_id=run_id,
            app_version=settings.app_version,
            prompt_versions=settings.prompt_versions,
            run_ended=run_ended,
            planning_trace_id=costs.planning_trace_id,
            execution_trace_id=costs.execution_trace_id,
            input_tokens=sum(node.input_tokens for node in nodes),
            output_tokens=sum(node.output_tokens for node in nodes),
            unmeasured_calls=sum(node.unmeasured_calls for node in nodes),
            nodes=costs.nodes,
            complexity=costs.complexity,
        ),
    )


def read_tracing_project(client: Client) -> Optional[TracerSession]:
    """Read the LangSmith project the worker's traces go to.

    Args:
        client: The LangSmith client.

    Returns:
        The project, or None when no LangSmith agent is set.
    """
    address = address_from_env()
    if address is None:
        return None
    # LangSmith names the project after the agent and its environment
    project = client.read_project(
        project_name=f'{address["id"]}-{address["environment"].lower()}'
    )
    return project


def choose_trace_scores(
    usage: RunUsage, is_planning_trace: bool, run_ended: bool
) -> dict[str, float]:
    """Choose which costs and times go on one of a run's traces as scores.

    Args:
        usage: The run's cost and time.
        is_planning_trace: True for the trace of the planning, False for
            the trace of everything after plan review.
        run_ended: True when the run ended in this trace, so the trace also
            gets the totals of the whole run.

    Returns:
        The scores by name, e.g. {'planning_cost_usd': 0.41,
        'planning_runtime_seconds': 96.2}. A cost that is not known is
        left out.
    """
    part = 'planning' if is_planning_trace else 'execution'
    names = [f'{part}_cost_usd', f'{part}_runtime_seconds']
    if run_ended:
        names += ['cost_usd', 'runtime_seconds']
    scores = usage.model_dump(include=set(names), exclude_none=True)
    return scores


def send_trace_scores(trace_id: str, scores: dict[str, float]) -> None:
    """Send scores to a LangSmith trace.

    Args:
        trace_id: The trace's id.
        scores: The scores by name, e.g. {'cost_usd': 1.28}.

    Returns:
        None; a failure is only logged. It waits until LangSmith has the
        trace, so run it in its own thread when nothing may wait for it.
    """
    try:
        client = get_cached_client()
        # the trace has to arrive before a score can be added to it
        client.flush()
        for name, score in scores.items():
            client.create_feedback(
                trace_id=trace_id,
                key=name,
                score=score,
                # the agent and environment that traces are sent to
                address=address_from_env(),
                # S3 keeps the numbers, so the trace needs no longer and
                # more expensive retention
                extend_trace_retention=False,
            )
    except Exception as error:
        log.warning(
            '⚠️ [run_records] scores not sent to LangSmith trace=%s error=%r',
            trace_id,
            error,
        )
