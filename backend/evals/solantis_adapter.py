"""Run Solantis on one dataset through its API, for solantis-evals."""

import time
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

import fsspec  # type: ignore[import-untyped]
import httpx
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from compare_langsmith_with_s3 import read_run_file
from pydantic import TypeAdapter
from pydantic_settings import BaseSettings, SettingsConfigDict
from solantis_evals import SystemOutput
from tool_call_scores import count_rejected_plans

from solantis_mvp.schemas.gate_reply import GateReply
from solantis_mvp.schemas.graph_response import GraphResponse, RunResult
from solantis_mvp.worker.helpers.run_records import (
    RunUsageRecord,
    ToolCallRecord,
)

SECONDS_BETWEEN_POLLS = 2.0
# a run that takes longer than this counts as failed
MAX_RUN_SECONDS = 30 * 60
# how long one request may take, uploads and downloads included
REQUEST_TIMEOUT_SECONDS = 60.0
# the task states in which the API has no result yet
WAITING_STATES = ('PENDING', 'STARTED', 'RETRY')


class EvalSettings(BaseSettings):
    """The settings only the evals need, from backend/.env."""

    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    # the address of the API, e.g. http://localhost:8000
    eval_api_url: str
    # the user all eval runs belong to; the API only accepts a UUID
    eval_user_id: UUID
    # the version of the tool call judge's prompt, the file
    # prompts/tool_call_judge_v{version}.md
    eval_judge_prompt_version: str = '0'


settings = EvalSettings()  # type: ignore[call-arg]


class SolantisRunError(Exception):
    """A Solantis run that gave no filled table."""

    def __init__(self, run_id: str, reason: str) -> None:
        """Build the message from the run's id and the reason.

        Args:
            run_id: The run's id.
            reason: Why there is no filled table.

        Returns:
            None.
        """
        # the message is all solantis-evals keeps of a failed run
        super().__init__(f'run {run_id}: {reason}')


def read_task_id(response: httpx.Response) -> str:
    """Read the id of the task the API started.

    Args:
        response: The API's answer to an upload or a plan approval.

    Returns:
        The task's id.

    Raises:
        httpx.HTTPStatusError: The API rejected the request; the message
            holds the API's reason.
    """
    if response.is_error:
        raise httpx.HTTPStatusError(
            f'HTTP {response.status_code}: {response.text}',
            request=response.request,
            response=response,
        )
    task_id = response.json()['task_id']
    return task_id


def start_run(
    client: httpx.Client, input_path: str, source_paths: list[str]
) -> str:
    """Send a dataset and its source files to the API.

    Args:
        client: The client for the API.
        input_path: The dataset's local path or storage address.
        source_paths: The source files' paths or addresses.

    Returns:
        The id of the run the API started.
    """
    files = []
    for field, path in (
        ('target_file', input_path),
        *(('source_files', source_path) for source_path in source_paths),
    ):
        with fsspec.open(path, 'rb') as file:
            files.append((field, (PurePosixPath(path).name, file.read())))
    response = client.post('/tasks/enqueue', files=files)
    # a run's first task has the run's id
    run_id = read_task_id(response)
    return run_id


def wait_for_task(
    client: httpx.Client, run_id: str, task_id: str, deadline: float
) -> GraphResponse:
    """Poll the API until a task ends.

    Args:
        client: The client for the API.
        run_id: The id of the run the task belongs to.
        task_id: The task to wait for.
        deadline: The time.monotonic() at which to give up.

    Returns:
        What the run answered: its question to the user, or its result.

    Raises:
        SolantisRunError: The task failed or did not end in time.
    """
    reply: dict[str, Any] = {'state': 'PENDING'}
    while reply['state'] in WAITING_STATES:
        if time.monotonic() > deadline:
            raise SolantisRunError(
                run_id, f'not done after {MAX_RUN_SECONDS // 60} minutes'
            )
        time.sleep(SECONDS_BETWEEN_POLLS)
        try:
            response = client.get(f'/tasks/result/{task_id}')
        # a short connection drop must not lose a run that costs money
        except httpx.TransportError:
            continue
        if response.is_server_error:
            continue
        response.raise_for_status()
        reply = response.json()
    if reply['state'] != 'SUCCESS':
        raise SolantisRunError(run_id, f'{reply["state"]}: {reply["error"]}')
    graph_response = GraphResponse.model_validate(reply['result'])
    return graph_response


def approve_plan(
    client: httpx.Client, run_id: str, response: GraphResponse
) -> str:
    """Approve the plan a run is waiting on.

    Args:
        client: The client for the API.
        run_id: The run's id.
        response: The run's answer, with its question to the user.

    Returns:
        The id of the task that continues the run.

    Raises:
        SolantisRunError: The run asks something else.
    """
    gate = response.gate
    if gate is None or gate.gate_kind != 'plan_approval':
        kind = None if gate is None else gate.gate_kind
        raise SolantisRunError(run_id, f'asked for {kind}, not plan_approval')
    reply = GateReply(
        run_id=run_id,
        interrupt_id=gate.interrupt_id,
        values={'decision': 'approve'},
    )
    api_response = client.post('/tasks/respond', json=reply.model_dump())
    task_id = read_task_id(api_response)
    return task_id


def download_table(run_id: str, result: RunResult, output_dir: str) -> str:
    """Download a run's filled table.

    Args:
        run_id: The run's id.
        result: The run's result.
        output_dir: The local folder to save the table in.

    Returns:
        The table's local path.

    Raises:
        SolantisRunError: The run ended with an error or without a table.
    """
    if result.errors:
        reasons = '; '.join(str(error['message']) for error in result.errors)
        raise SolantisRunError(run_id, reasons)
    if result.result_parquet_url is None:
        raise SolantisRunError(run_id, 'ended without a filled table')
    output_path = Path(output_dir) / 'filled.parquet'
    with httpx.stream(
        'GET', result.result_parquet_url, timeout=REQUEST_TIMEOUT_SECONDS
    ) as response:
        # the error of raise_for_status() would hold the signed download link
        if response.is_error:
            raise SolantisRunError(
                run_id, f'download failed with HTTP {response.status_code}'
            )
        with output_path.open('wb') as file:
            for chunk in response.iter_bytes():
                file.write(chunk)
    return str(output_path)


def read_run_usage(run_id: str) -> RunUsageRecord | None:
    """Read what a run cost and how long it took.

    Args:
        run_id: The run's id.

    Returns:
        The run's usage, or None when the worker saved none.
    """
    try:
        content = read_run_file(
            str(settings.eval_user_id), run_id, 'run_usage.json'
        )
    except ClientError as error:
        if error.response['Error']['Code'] != 'NoSuchKey':
            raise
        return None
    usage = RunUsageRecord.model_validate_json(content)
    return usage


def read_tool_calls(run_id: str) -> list[ToolCallRecord] | None:
    """Read the planner agent's tool calls of a run.

    Args:
        run_id: The run's id.

    Returns:
        The calls in order, or None when the worker saved none.
    """
    try:
        content = read_run_file(
            str(settings.eval_user_id), run_id, 'tool_calls.json'
        )
    except ClientError as error:
        if error.response['Error']['Code'] != 'NoSuchKey':
            raise
        return None
    tool_calls = TypeAdapter(list[ToolCallRecord]).validate_json(content)
    return tool_calls


def fill_table(
    input_path: str, source_paths: list[str], output_dir: str
) -> SystemOutput:
    """Let Solantis fill a dataset, with its plan approved as it is.

    Args:
        input_path: The dataset's local path or storage address.
        source_paths: The source files' paths or addresses.
        output_dir: The local folder to save the filled table in.

    Returns:
        The filled table's path, with the run's id, cost and time.

    Raises:
        SolantisRunError: The run gave no filled table.
    """
    deadline = time.monotonic() + MAX_RUN_SECONDS
    with httpx.Client(
        base_url=settings.eval_api_url,
        # the API only answers the user who started the run
        cookies={'solantis_user': str(settings.eval_user_id)},
        timeout=REQUEST_TIMEOUT_SECONDS,
    ) as client:
        run_id = start_run(client, input_path, source_paths)
        try:
            response = wait_for_task(client, run_id, run_id, deadline)
            # a run that finds nothing to fill ends without plan approval
            if response.final_response is None:
                task_id = approve_plan(client, run_id, response)
                response = wait_for_task(client, run_id, task_id, deadline)
            if response.final_response is None:
                raise SolantisRunError(run_id, 'asked a second question')
            output_path = download_table(
                run_id, response.final_response, output_dir
            )
        except httpx.HTTPError as error:
            raise SolantisRunError(run_id, repr(error)) from error

    usage = read_run_usage(run_id)
    tool_calls = read_tool_calls(run_id)
    values: dict[str, str | float | None] = {
        'run_id': run_id,
        'rejected_plans': (
            None if tool_calls is None else count_rejected_plans(tool_calls)
        ),
    }
    if usage is not None:
        values |= {
            'planning_cost_usd': usage.planning_cost_usd,
            'planning_seconds': usage.planning_runtime_seconds,
            'execution_cost_usd': usage.execution_cost_usd,
            'execution_seconds': usage.execution_runtime_seconds,
        }
    # a value the worker could not measure is left out
    metadata = {
        name: value for name, value in values.items() if value is not None
    }
    return SystemOutput(output_path=output_path, metadata=metadata)
