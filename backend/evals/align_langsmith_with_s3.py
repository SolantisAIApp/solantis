"""Check that a run's LangSmith traces match its files in S3 and fix them."""

import argparse
import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from typing import Any, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from langsmith import APIError, Client
from langsmith.address import address_from_env
from langsmith.types.run import Run
from langsmith.utils import LangSmithError
from pydantic import BaseModel, TypeAdapter

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.run_records import (
    RunUsageRecord,
    ToolCallRecord,
    choose_trace_scores,
    s3,
    save_run_record,
)

# how long to wait for the traces to arrive in LangSmith, and between tries
MAX_WAIT_SECONDS = 120
SECONDS_BETWEEN_TRIES = 5
# LangSmith stores a score with 4 decimals
SCORE_TOLERANCE = 0.0001
MAX_SECONDS_APART = 1.0
# LangSmith prices LLM calls from its own list, which differs slightly
MAX_COST_SHARE_APART = 0.01
MATCHES_SCORE = 'matches_s3'
# what the LangSmith client raises when LangSmith is slow or unreachable
LANGSMITH_ERRORS = (APIError, LangSmithError)
# the longest value shown in the printed table and in a score's comment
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
    # True when the LangSmith value was replaced with the S3 value
    corrected: bool = False


class LangSmithCheck(BaseModel):
    """The result of comparing a run's LangSmith traces with S3."""

    run_id: str
    checked_at: datetime
    # why the traces could not be compared; empty when they were
    not_checked_reason: str = ''
    rows: list[CheckRow] = []


class RunTraces(BaseModel):
    """The entries of a run's traces; none until LangSmith has the trace."""

    model_config = {'arbitrary_types_allowed': True}

    # each trace's entries and scores by trace name, e.g. {'planning': [...]}
    entries: dict[str, list[Run]] = {}
    scores: dict[str, dict[str, list[Any]]] = {}


def read_run_file(run_id: str, file_name: str) -> bytes:
    """Read one of a run's files from S3.

    Args:
        run_id: The run's id.
        file_name: The file's name, e.g. 'run_usage.json'.

    Returns:
        The file's content.
    """
    folder = urlparse(f'{settings.eval_records_uri.rstrip("/")}/{run_id}')
    response = s3.get_object(
        Bucket=folder.netloc, Key=f'{folder.path.lstrip("/")}/{file_name}'
    )
    content = response['Body'].read()
    return content


def find_root(entries: list[Run]) -> Optional[Run]:
    """Find the top entry of a trace.

    Args:
        entries: The trace's entries.

    Returns:
        The top entry, or None while it has not arrived or not ended.
    """
    root = next(
        (entry for entry in entries if entry.is_root and entry.end_time), None
    )
    return root


async def read_traces(
    client: Client, project_id: str, trace_ids: dict[str, str]
) -> RunTraces:
    """Read a run's traces and their scores from LangSmith.

    Args:
        client: The LangSmith client.
        project_id: The LangSmith project the traces are in.
        trace_ids: The trace ids by name, e.g. {'planning': '0193...'}.

    Returns:
        The entries and scores LangSmith has so far.
    """
    traces = RunTraces()
    for trace_name, trace_id in trace_ids.items():
        pages = client.runs.query(
            project_ids=[project_id],
            trace_id=trace_id,
            min_start_time=datetime.now(timezone.utc) - timedelta(days=30),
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
        traces.entries[trace_name] = [entry async for entry in pages]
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
    # and id, so it names the parent and sorts by time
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
    """Compare the planner agent's tool calls one by one.

    Args:
        saved_calls: The calls in S3.
        entries: The planning trace's entries.

    Returns:
        One row per call. A call only one side has is compared with None.
    """
    rows = []
    for position, (saved, traced) in enumerate(
        zip_longest(saved_calls, read_traced_tool_calls(entries)), start=1
    ):
        in_s3 = None
        if saved is not None:
            in_s3 = saved.model_dump(
                include={'name', 'arguments', 'status', 'result'}
            )
            if isinstance(saved.arguments, str):
                in_s3['arguments'] = {'arguments': saved.arguments}
            # a failed call has no result in LangSmith, only an error
            if saved.status == 'failed':
                in_s3['result'] = ''
        if in_s3 is not None and traced is not None:
            # LangSmith also shows the arguments our code adds to a call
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


def compare_numbers(
    usage: RunUsageRecord, roots: dict[str, Run]
) -> list[CheckRow]:
    """Compare the tokens, time and cost LangSmith measured by itself.

    Args:
        usage: The run's cost and time in S3.
        roots: Each trace's top entry by trace name.

    Returns:
        One row per number.
    """
    rows = []
    for name, in_s3, field in (
        ('input tokens', usage.input_tokens, 'prompt_tokens'),
        ('output tokens', usage.output_tokens, 'completion_tokens'),
    ):
        in_langsmith = sum(getattr(root, field) or 0 for root in roots.values())
        rows.append(
            CheckRow(
                trace='run',
                name=name,
                in_s3=in_s3,
                in_langsmith=in_langsmith,
                matches=in_s3 == in_langsmith,
            )
        )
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


def compare_scores(usage: RunUsageRecord, traces: RunTraces) -> list[CheckRow]:
    """Compare the scores we sent to LangSmith with S3.

    Args:
        usage: The run's cost and time in S3.
        traces: The run's traces.

    Returns:
        One row per score; a missing score is None.
    """
    rows = []
    for trace_name, trace_scores in traces.scores.items():
        is_last_trace = trace_name == 'execution' or 'execution' not in (
            traces.scores
        )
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
                    name=name,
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


def set_score(
    client: Client,
    trace_id: str,
    existing_scores: list[Any],
    name: str,
    value: float,
    comment: Optional[str] = None,
) -> None:
    """Set a score of a trace, replacing the one it has.

    Args:
        client: The LangSmith client.
        trace_id: The trace's id.
        existing_scores: The trace's scores with this name.
        name: The score's name.
        value: The new value.
        comment: Why the score has this value.

    Returns:
        None.
    """
    for score in existing_scores:
        client.update_feedback(score.id, score=value, comment=comment)
    if not existing_scores:
        client.create_feedback(
            trace_id=trace_id,
            key=name,
            score=value,
            comment=comment,
            address=address_from_env(),
            # S3 keeps the numbers, so the trace needs no longer retention
            extend_trace_retention=False,
        )


def shorten(value: Any) -> str:
    """Shorten a value for the table and for comments.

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
    """Say what differs in a row.

    Args:
        row: A row that does not match.

    Returns:
        E.g. 'tool call 5 (check_target_lookup_step): different result'.
    """
    if isinstance(row.in_s3, dict) and isinstance(row.in_langsmith, dict):
        fields = [
            field
            for field in row.in_s3
            if row.in_s3[field] != row.in_langsmith[field]
        ]
        difference = f'{row.name}: different {", ".join(fields)}'
    else:
        difference = (
            f'{row.name}: S3 has {shorten(row.in_s3)}, LangSmith has '
            f'{shorten(row.in_langsmith)}'
        )
    return difference


def print_check(check: LangSmithCheck) -> None:
    """Print the result as a table.

    Args:
        check: The result.

    Returns:
        None.
    """
    if check.not_checked_reason:
        print(f'⚠️ Not checked: {check.not_checked_reason}')
        return
    for row in check.rows:
        mark = (
            '🔧 corrected' if row.corrected else '✅' if row.matches else '❌'
        )
        print(
            f'{mark} {row.trace} | {row.name} | S3: {shorten(row.in_s3)} | '
            f'LangSmith: {shorten(row.in_langsmith)}'
        )


async def check_run(run_id: str) -> LangSmithCheck:
    """Compare a run's traces with S3 and correct our scores in LangSmith.

    Args:
        run_id: The run's id.

    Returns:
        The result, with each compared value.
    """
    check = LangSmithCheck(run_id=run_id, checked_at=datetime.now(timezone.utc))
    usage = RunUsageRecord.model_validate_json(
        read_run_file(run_id, 'run_usage.json')
    )
    saved_calls = TypeAdapter(list[ToolCallRecord]).validate_json(
        read_run_file(run_id, 'tool_calls.json')
    )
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
    # LangSmith names an agent environment's project after both
    address = address_from_env()
    if address is None:
        check.not_checked_reason = 'LANGSMITH_AGENT_ID is not set'
        return check
    project = client.read_project(
        project_name=f'{address["id"]}-{address["environment"].lower()}'
    )

    # LangSmith receives a trace in parts, so read it again until it matches
    # or the time is up
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    while True:
        read_error = ''
        try:
            traces = await read_traces(client, str(project.id), trace_ids)
        except LANGSMITH_ERRORS as error:
            traces = RunTraces()
            read_error = f': {error}'
        roots = {
            name: root
            for name, entries in traces.entries.items()
            if (root := find_root(entries)) is not None
        }
        is_complete = len(roots) == len(trace_ids)
        if is_complete:
            measured_rows = [
                *compare_tool_calls(saved_calls, traces.entries['planning']),
                *compare_numbers(usage, roots),
            ]
            score_rows = compare_scores(usage, traces)
            has_all_scores = all(
                row.in_langsmith is not None for row in score_rows
            )
            if has_all_scores and all(row.matches for row in measured_rows):
                break
        if time.monotonic() > deadline:
            break
        await asyncio.sleep(SECONDS_BETWEEN_TRIES)

    if not is_complete:
        check.not_checked_reason = (
            f'the traces did not arrive within {MAX_WAIT_SECONDS} seconds'
            f'{read_error}'
        )
        return check

    for row in score_rows:
        if not row.matches:
            set_score(
                client,
                trace_ids[row.trace],
                traces.scores[row.trace].get(row.name, []),
                row.name,
                row.in_s3,
            )
            row.corrected = True

    check.rows = [*measured_rows, *score_rows]
    for trace_name, trace_id in trace_ids.items():
        differences = [
            describe_difference(row)
            for row in check.rows
            if row.trace in (trace_name, 'run')
            and not row.matches
            and not row.corrected
        ]
        set_score(
            client,
            trace_id,
            traces.scores[trace_name].get(MATCHES_SCORE, []),
            MATCHES_SCORE,
            0 if differences else 1,
            '; '.join(differences) or 'Everything matches S3.',
        )
    return check


def main() -> None:
    """Check the run named on the command line and save the result in S3.

    Returns:
        None; the exit code is 0 when everything matches, 1 when something
        differs and 2 when the traces could not be checked.
    """
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', help='The id of a run saved in S3')
    run_id = parser.parse_args().run_id
    if not settings.eval_records_uri:
        sys.exit('EVAL_RECORDS_URI is not set, so there are no files to read')

    try:
        check = asyncio.run(check_run(run_id))
    except LANGSMITH_ERRORS as error:
        check = LangSmithCheck(
            run_id=run_id,
            checked_at=datetime.now(timezone.utc),
            not_checked_reason=f'LangSmith did not answer: {error}',
        )
    print_check(check)
    # {EVAL_RECORDS_URI}/{run_id}/langsmith_check.json in S3: shows whether
    # LangSmith and S3 hold the same data for this run
    save_run_record(run_id, 'langsmith_check.json', check)
    if check.not_checked_reason:
        sys.exit(2)
    if any(not row.matches and not row.corrected for row in check.rows):
        sys.exit(1)


if __name__ == '__main__':
    main()
