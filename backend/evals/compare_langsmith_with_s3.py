"""Warn when a run's LangSmith traces and its files in S3 differ."""

import argparse
import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from typing import Any

from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from dotenv import load_dotenv
from langsmith import APIError, Client
from langsmith.address import address_from_env
from langsmith.schemas import TracerSession
from langsmith.types.run import Run
from langsmith.utils import LangSmithError
from pydantic import BaseModel, TypeAdapter

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.run_records import (
    RunUsageRecord,
    ToolCallRecord,
    choose_trace_scores,
    locate_run_file,
    s3,
    save_run_record,
)

# how long to wait for the traces to arrive in LangSmith, and between tries
MAX_WAIT_SECONDS = 120
SECONDS_BETWEEN_TRIES = 5
# how far apart two values may be and still match:
# LangSmith stores a score with 4 decimals
SCORE_TOLERANCE = 0.0001
# the worker and LangSmith start and stop their clocks at different moments
MAX_SECONDS_APART = 1.0
# LangSmith prices LLM calls from its own list, which differs slightly
MAX_COST_SHARE_APART = 0.01
# the LangSmith score that marks a trace that differs from S3
MATCHES_SCORE = 'matches_s3'
# what the LangSmith client raises when LangSmith is slow or unreachable
LANGSMITH_ERRORS = (APIError, LangSmithError)
# the longest value shown in a warning
MAX_SHOWN_CHARS = 60


class CheckRow(BaseModel):
    """One value of a run, as S3 and as LangSmith have it."""

    # 'planning', 'execution', or 'run' for a total of both traces
    trace: str
    # e.g. 'tool call 3 (explore_target_rows)' or 'score cost_usd'
    name: str
    in_s3: Any
    in_langsmith: Any
    matches: bool


class LangSmithCheck(BaseModel):
    """The result of comparing a run's LangSmith traces with S3."""

    run_id: str
    checked_at: datetime
    # why the traces could not be compared; empty when they were
    not_checked_reason: str = ''
    rows: list[CheckRow] = []


class RunTraces(BaseModel):
    """What LangSmith has about a run, by trace name."""

    model_config = {'arbitrary_types_allowed': True}

    # every LLM call, tool call and graph node of a trace, e.g.
    # {'planning': [...], 'execution': [...]}
    entries: dict[str, list[Run]] = {}
    # the top entry of each trace that has ended, with the trace's totals
    roots: dict[str, Run] = {}
    # each trace's scores by name, e.g. {'planning': {'cost_usd': [...]}}
    scores: dict[str, dict[str, list[Any]]] = {}


def read_run_file(user_id: str, run_id: str, file_name: str) -> bytes:
    """Read one of a run's files from S3.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        file_name: The file's name, e.g. 'run_usage.json'.

    Returns:
        The file's content.
    """
    bucket, key = locate_run_file(user_id, run_id, file_name)
    response = s3.get_object(Bucket=bucket, Key=key)
    content = response['Body'].read()
    return content


def read_tracing_project(client: Client) -> TracerSession | None:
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


async def read_traces(
    client: Client, project_id: str, trace_ids: dict[str, str]
) -> RunTraces:
    """Read a run's traces and their scores from LangSmith.

    Args:
        client: The LangSmith client.
        project_id: The LangSmith project the traces are in.
        trace_ids: The trace ids by name, e.g. {'planning': '0193...'}.

    Returns:
        What LangSmith has so far. A trace without a top entry has not fully
        arrived yet.
    """
    traces = RunTraces()
    for trace_name, trace_id in trace_ids.items():
        pages = client.runs.query(
            project_ids=[project_id],
            trace_id=trace_id,
            min_start_time=datetime.now(timezone.utc) - timedelta(days=30),
            # the top entry's tokens and cost include everything below it
            include_subtree_usage=True,
            selects=[
                'ID',
                'NAME',
                'RUN_TYPE',
                'IS_ROOT',
                'DOTTED_ORDER',
                'END_TIME',
                'LATENCY_SECONDS',
                'ERROR',
                'METADATA',
                'INPUTS',
                'OUTPUTS',
                'PROMPT_TOKENS',
                'COMPLETION_TOKENS',
                'TOTAL_COST',
            ],
        )
        entries = [entry async for entry in pages]
        traces.entries[trace_name] = entries
        for entry in entries:
            if entry.is_root and entry.end_time:
                traces.roots[trace_name] = entry
        scores: dict[str, list[Any]] = {}
        for score in client.list_feedback(run_ids=[trace_id]):
            scores.setdefault(score.key, []).append(score)
        traces.scores[trace_name] = scores
    return traces


def read_traced_tool_calls(entries: list[Run]) -> list[dict[str, Any]]:
    """Read the planner agent's tool calls from the planning trace.

    Args:
        entries: The trace's entries.

    Returns:
        One dict per call in the order they were made, e.g. {'name':
        'explore_target_rows', 'arguments': {...}, 'status': 'ran',
        'result': '...'}. The arguments also hold what our code adds.
    """
    planner_orders = {
        entry.dotted_order for entry in entries if entry.name == 'planner'
    }
    # an entry's dotted order is its parent's, a dot, and its own start time
    # and id. So it shows which tools the planner node called itself, and
    # sorting by it puts the calls in the order they were made
    tool_entries = sorted(
        (
            entry
            for entry in entries
            if entry.run_type == 'tool'
            and (entry.dotted_order or '').rpartition('.')[0] in planner_orders
        ),
        key=lambda entry: entry.dotted_order or '',
    )
    calls = [
        {
            'name': entry.name,
            'arguments': entry.inputs or {},
            # the worker sets the status only on calls that ran no tool, e.g.
            # 'blocked'. LangSmith traced the others itself
            'status': (entry.metadata or {}).get(
                'status', 'failed' if entry.error else 'ran'
            ),
            'result': (entry.outputs or {}).get('output', ''),
        }
        for entry in tool_entries
    ]
    return calls


def compare_tool_calls(
    saved_calls: list[ToolCallRecord], entries: list[Run]
) -> list[CheckRow]:
    """Compare the planner agent's tool calls one by one, in their order.

    S3: the calls in tool_calls.json. LangSmith: the tool entries directly
    under the planner node in the planning trace. A difference means that a
    call is missing on one side, or that our code saved something else than
    the planner agent got back.

    Args:
        saved_calls: The calls in tool_calls.json.
        entries: The planning trace's entries.

    Returns:
        One row per call. A call only one side has is compared with None.
    """
    rows = []
    # the first call in S3 with the first in LangSmith, and so on
    for position, (saved, traced) in enumerate(
        zip_longest(saved_calls, read_traced_tool_calls(entries)), start=1
    ):
        in_s3 = None
        if saved is not None:
            in_s3 = saved.model_dump(
                include={'name', 'arguments', 'status', 'result'}
            )
            # arguments that are not valid JSON are a text. The trace holds
            # them in a dict, because LangSmith only takes dicts
            if isinstance(saved.arguments, str):
                in_s3['arguments'] = {'arguments': saved.arguments}
            # a failed call has no result in LangSmith, only an error
            if saved.status == 'failed':
                in_s3['result'] = ''
        if in_s3 is not None and traced is not None:
            # LangSmith also shows the arguments our code adds to a call, such
            # as the dataset. Compare only those the LLM wrote
            traced['arguments'] = {
                name: traced['arguments'][name]
                for name in in_s3['arguments']
                if name in traced['arguments']
            }
        tool_name = saved.name if saved is not None else traced['name']
        rows.append(
            CheckRow(
                trace='planning',
                name=f'tool call {position} ({tool_name})',
                in_s3=in_s3,
                in_langsmith=traced,
                matches=in_s3 == traced,
            )
        )
    return rows


def compare_tokens(
    usage: RunUsageRecord, roots: dict[str, Run]
) -> list[CheckRow]:
    """Compare the tokens of all LLM calls in the run.

    S3: the totals in run_usage.json, which our code adds up call by call.
    LangSmith: the totals it counted itself, for both traces together. More
    tokens in LangSmith mean that our code forgot to count an LLM call, so
    the cost in S3 is too low.

    Args:
        usage: The content of run_usage.json.
        roots: Each trace's top entry by trace name.

    Returns:
        One row for the input tokens and one for the output tokens.
    """
    traced_input = sum(root.prompt_tokens or 0 for root in roots.values())
    traced_output = sum(root.completion_tokens or 0 for root in roots.values())
    rows = [
        CheckRow(
            trace='run',
            name='input tokens',
            in_s3=usage.input_tokens,
            in_langsmith=traced_input,
            matches=usage.input_tokens == traced_input,
        ),
        CheckRow(
            trace='run',
            name='output tokens',
            in_s3=usage.output_tokens,
            in_langsmith=traced_output,
            matches=usage.output_tokens == traced_output,
        ),
    ]
    return rows


def compare_time_and_cost(
    usage: RunUsageRecord, roots: dict[str, Run]
) -> list[CheckRow]:
    """Compare the time and cost of each trace.

    S3: the planning and execution time and cost in run_usage.json. LangSmith:
    the time it measured itself, and the LLM cost from its own price list plus
    the web search cost the worker adds to the trace. A different cost mostly
    means that one of the two price lists is wrong.

    Args:
        usage: The content of run_usage.json.
        roots: Each trace's top entry by trace name.

    Returns:
        Two rows per trace.
    """
    rows = []
    for trace_name, root in roots.items():
        seconds = getattr(usage, f'{trace_name}_runtime_seconds')
        traced_seconds = root.latency_seconds or 0.0
        rows.append(
            CheckRow(
                trace=trace_name,
                name=f'{trace_name} seconds',
                in_s3=seconds,
                in_langsmith=traced_seconds,
                matches=abs(seconds - traced_seconds) <= MAX_SECONDS_APART,
            )
        )
        cost = getattr(usage, f'{trace_name}_cost_usd')
        traced_cost = root.total_cost or 0.0
        rows.append(
            CheckRow(
                trace=trace_name,
                name=f'{trace_name} cost by LangSmith',
                in_s3=cost,
                in_langsmith=traced_cost,
                matches=cost is not None
                and abs(cost - traced_cost) <= MAX_COST_SHARE_APART * cost,
            )
        )
    return rows


def compare_scores(
    usage: RunUsageRecord, scores: dict[str, dict[str, list[Any]]]
) -> list[CheckRow]:
    """Compare the cost and time scores that the worker sent to LangSmith.

    S3: the cost and time in run_usage.json. LangSmith: the scores on each
    trace, e.g. planning_cost_usd, which the worker sent from the same
    numbers. A missing score means that the worker stopped or LangSmith was
    down before it arrived.

    Args:
        usage: The content of run_usage.json.
        scores: Each trace's scores by trace name and score name.

    Returns:
        One row per score; a missing score is None.
    """
    rows = []
    for trace_name, trace_scores in scores.items():
        # the trace in which the run ended also has the totals of the run
        is_last_trace = trace_name == 'execution' or 'execution' not in scores
        expected_scores = choose_trace_scores(
            usage,
            is_planning_trace=trace_name == 'planning',
            run_ended=usage.run_ended and is_last_trace,
        )
        for name, value in expected_scores.items():
            sent_values = [
                score.score
                for score in trace_scores.get(name, [])
                if score.score is not None
            ]
            rows.append(
                CheckRow(
                    trace=trace_name,
                    name=f'score {name}',
                    in_s3=value,
                    in_langsmith=sent_values[0] if sent_values else None,
                    matches=bool(sent_values)
                    and all(
                        abs(value - sent_value) < SCORE_TOLERANCE
                        for sent_value in sent_values
                    ),
                )
            )
    return rows


def shorten(value: Any) -> str:
    """Shorten a value for a warning.

    Args:
        value: Any value, e.g. a tool call.

    Returns:
        Its text on one line, cut after 60 characters.
    """
    text = ' '.join(str(value).split())
    shortened = (
        text if len(text) <= MAX_SHOWN_CHARS else f'{text[:MAX_SHOWN_CHARS]}…'
    )
    return shortened


def describe_difference(row: CheckRow) -> str:
    """Say what differs in a row, with both values.

    Args:
        row: A row that does not match.

    Returns:
        E.g. 'input tokens: S3 has 8000, LangSmith has 9000'.
    """
    name, in_s3, in_langsmith = row.name, row.in_s3, row.in_langsmith
    # of a tool call, show only the parts that differ, e.g. its result
    if isinstance(in_s3, dict) and isinstance(in_langsmith, dict):
        fields = [
            field for field in in_s3 if in_s3[field] != in_langsmith[field]
        ]
        name = f'{name} {", ".join(fields)}'
        in_s3 = ', '.join(str(in_s3[field]) for field in fields)
        in_langsmith = ', '.join(str(in_langsmith[field]) for field in fields)
    difference = (
        f'{name}: S3 has {shorten(in_s3)}, LangSmith has '
        f'{shorten(in_langsmith)}'
    )
    return difference


def mark_different_traces(
    client: Client,
    trace_ids: dict[str, str],
    traces: RunTraces,
    rows: list[CheckRow],
) -> None:
    """Add a score to each trace in LangSmith that differs from S3.

    Whoever opens or filters traces in LangSmith then sees which ones not to
    trust, and why. A trace that matches gets no score.

    Args:
        client: The LangSmith client.
        trace_ids: The trace ids by name.
        traces: What LangSmith has about the run.
        rows: The compared values.

    Returns:
        None.
    """
    for trace_name, trace_id in trace_ids.items():
        # a score from an earlier check of this run may be outdated
        for score in traces.scores[trace_name].get(MATCHES_SCORE, []):
            client.delete_feedback(score.id)
        # the tokens are compared for both traces together, so a difference
        # there marks both
        differences = [
            describe_difference(row)
            for row in rows
            if row.trace in (trace_name, 'run') and not row.matches
        ]
        if differences:
            client.create_feedback(
                trace_id=trace_id,
                key=MATCHES_SCORE,
                score=0,
                comment='; '.join(differences),
                address=address_from_env(),
                # S3 keeps the numbers, so the trace needs no longer retention
                extend_trace_retention=False,
            )


async def check_run(
    user_id: str, run_id: str, deadline: float
) -> LangSmithCheck:
    """Compare everything S3 and LangSmith both have about a run.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        deadline: The time.monotonic() until which to wait for traces that
            are missing or differ. They are read at least once.

    Returns:
        The result, with each compared value.
    """
    check = LangSmithCheck(run_id=run_id, checked_at=datetime.now(timezone.utc))

    # S3: what the worker saved during the run
    usage = RunUsageRecord.model_validate_json(
        read_run_file(user_id, run_id, 'run_usage.json')
    )
    saved_calls = TypeAdapter(list[ToolCallRecord]).validate_json(
        read_run_file(user_id, run_id, 'tool_calls.json')
    )

    # LangSmith: a run has one trace until plan review and one after it.
    # run_usage.json holds their ids
    trace_ids = {
        name: trace_id
        for name, trace_id in (
            ('planning', usage.planning_trace_id),
            ('execution', usage.execution_trace_id),
        )
        if trace_id is not None
    }
    if 'planning' not in trace_ids:
        check.not_checked_reason = 'the run was not traced'
        return check
    client = Client()
    project = read_tracing_project(client)
    if project is None:
        check.not_checked_reason = 'LANGSMITH_AGENT_ID is not set'
        return check

    # a trace arrives in parts, so a difference can just mean that a part is
    # still missing. Compare again until everything matches, two reads in a
    # row find the same values, or time is up
    previous_rows: list[CheckRow] | None = None
    while True:
        read_error = ''
        try:
            traces = await read_traces(client, str(project.id), trace_ids)
        except LANGSMITH_ERRORS as error:
            traces = RunTraces()
            read_error = f': {error}'
        has_all_traces = len(traces.roots) == len(trace_ids)
        if has_all_traces:
            check.rows = [
                *compare_tool_calls(saved_calls, traces.entries['planning']),
                *compare_tokens(usage, traces.roots),
                *compare_time_and_cost(usage, traces.roots),
                *compare_scores(usage, traces.scores),
            ]
        everything_matches = has_all_traces and all(
            row.matches for row in check.rows
        )
        nothing_changed = has_all_traces and check.rows == previous_rows
        if everything_matches or nothing_changed or time.monotonic() > deadline:
            break
        if has_all_traces:
            previous_rows = check.rows
        await asyncio.sleep(SECONDS_BETWEEN_TRIES)

    if not has_all_traces:
        check.rows = []
        check.not_checked_reason = (
            f'the traces did not arrive in LangSmith in time{read_error}'
        )
        return check
    mark_different_traces(client, trace_ids, traces, check.rows)
    return check


def check_and_save(
    user_id: str, run_id: str, deadline: float
) -> LangSmithCheck:
    """Compare a run's LangSmith traces with S3 and save the result in S3.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        deadline: The time.monotonic() until which to wait for the traces.

    Returns:
        The result. It says why when the run could not be checked.
    """
    not_checked_reason = ''
    try:
        check = asyncio.run(check_run(user_id, run_id, deadline))
    except LANGSMITH_ERRORS as error:
        not_checked_reason = f'LangSmith did not answer: {error}'
    # a run that failed early has not saved all its files
    except ClientError as error:
        if error.response['Error']['Code'] != 'NoSuchKey':
            raise
        not_checked_reason = 'the run has no run_usage.json or tool_calls.json'
    if not_checked_reason:
        check = LangSmithCheck(
            run_id=run_id,
            checked_at=datetime.now(timezone.utc),
            not_checked_reason=not_checked_reason,
        )
    # {EVAL_STORAGE_URI}/{user_id}/{run_id}/langsmith_check.json in S3: both
    # values of everything that was compared, also of what matches
    save_run_record(user_id, run_id, 'langsmith_check.json', check)
    return check


def list_warnings(check: LangSmithCheck) -> list[str]:
    """List what differs between LangSmith and S3, one warning per value.

    Args:
        check: The result of comparing a run.

    Returns:
        The warnings, e.g. ['⚠️  Run {run_id}, run, input tokens: S3 has 8000,
        LangSmith has 9000']; empty when everything matches.
    """
    if check.not_checked_reason:
        return [
            f'⚠️  Run {check.run_id} not checked: {check.not_checked_reason}'
        ]
    warnings = [
        f'⚠️  Run {check.run_id}, {row.trace}, {describe_difference(row)}'
        for row in check.rows
        if not row.matches
    ]
    return warnings


def main() -> None:
    """Check the run named on the command line and save the result in S3.

    Returns:
        None; the exit code is 0 when everything matches, 1 when something
        differs and 2 when the traces could not be checked.
    """
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('user_id', help='The id of the user the run is of')
    parser.add_argument('run_id', help='The id of a run saved in S3')
    arguments = parser.parse_args()
    if not settings.eval_storage_uri:
        sys.exit('EVAL_STORAGE_URI is not set, so there are no files to read')

    check = check_and_save(
        arguments.user_id,
        arguments.run_id,
        time.monotonic() + MAX_WAIT_SECONDS,
    )
    warnings = list_warnings(check)
    for warning in warnings:
        print(warning)
    if check.not_checked_reason:
        sys.exit(2)
    if warnings:
        sys.exit(1)


if __name__ == '__main__':
    main()
