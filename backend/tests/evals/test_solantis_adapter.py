"""Test of an evaluation from the upload of a dataset to its scores and cost.

The API's replies are made up, because real runs cost money. They are built
and checked with the API's own schemas. A store in memory replaces S3.
"""

import os
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).parents[2]
USER_ID = '11111111-2222-4333-8444-555555555555'
# set before the evals are imported, since their settings are read on import
load_dotenv(BACKEND_DIR / '.env.example')
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['EVAL_API_URL'] = 'http://127.0.0.1:1'
os.environ['EVAL_USER_ID'] = USER_ID
# the evaluation script is started from its own folder's path
sys.path.insert(0, str(BACKEND_DIR / 'evals'))

import compare_langsmith_with_s3  # noqa: E402
import polars as pl  # noqa: E402
import run_evaluation  # noqa: E402
import solantis_adapter  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import (  # noqa: E402
    FastAPI,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import TypeAdapter  # noqa: E402
from solantis_evals.config import EvalConfig, load_config  # noqa: E402

from solantis_mvp.schemas.gate_reply import GateReply  # noqa: E402
from solantis_mvp.schemas.graph_response import (  # noqa: E402
    GraphResponse,
    HumanGatePayload,
    RunResult,
)
from solantis_mvp.worker.config import settings  # noqa: E402
from solantis_mvp.worker.helpers.run_records import (  # noqa: E402
    RunUsageRecord,
    ToolCallRecord,
)

DATA_DIR = BACKEND_DIR / 'tests' / 'data'
DATASET = DATA_DIR / 'rental_listings_typed_nulls.parquet'
SOURCE = DATA_DIR / 'surveyor_rent_log.parquet'
RECORDS_URI = 's3://test-evals-bucket/offline/runs'
FAILURE_MESSAGE = 'The plan could not be carried out.'


def fill_dataset() -> pl.DataFrame:
    """Fill the rental listings' 4 empty cells with their correct values."""
    listing = pl.col('listing_id')
    filled_df = pl.read_parquet(DATASET).with_columns(
        pl.when(listing.is_in(['L003', 'L004']))
        .then(pl.lit('NY'))
        .otherwise(pl.col('state'))
        .alias('state'),
        pl.when(listing == 'L006')
        .then(pl.lit('2875'))
        .when(listing == 'L010')
        .then(pl.lit('6026'))
        .otherwise(pl.col('listed_rent_usd'))
        .alias('listed_rent_usd'),
    )
    return filled_df


class MemoryStore:
    """Stands in for the S3 client, with its files in a dictionary."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        return {'Body': BytesIO(self.files[f's3://{Bucket}/{Key}'])}


class FakeSolantis:
    """Stands in for the API and its workers."""

    def __init__(self, failing_runs: list[int]) -> None:
        # the numbers of the runs that fail, e.g. [1] for the first
        self.failing_runs = failing_runs
        self.store = MemoryStore()
        self.run_ids: list[str] = []
        self.uploads: list[dict[str, bytes]] = []
        self.replies: list[GateReply] = []
        self.url = ''
        self.app = FastAPI()
        self.app.post('/tasks/enqueue', status_code=202)(self.enqueue)
        self.app.post('/tasks/respond', status_code=202)(self.respond)
        self.app.get('/tasks/result/{task_id}')(self.get_result)
        self.app.get('/download')(self.download)

    def check_user(self, request: Request) -> None:
        """Reject a caller the real API would not recognize."""
        if request.cookies.get('solantis_user') != USER_ID:
            raise HTTPException(status_code=403, detail='wrong user')

    def enqueue(
        self,
        request: Request,
        target_file: UploadFile = File(...),
        source_files: list[UploadFile] = File(default=[]),
    ) -> dict[str, str]:
        self.check_user(request)
        self.uploads.append(
            {
                str(upload.filename): upload.file.read()
                for upload in (target_file, *source_files)
            }
        )
        self.run_ids.append(str(uuid.uuid4()))
        return {'task_id': self.run_ids[-1]}

    def respond(self, request: Request, reply: GateReply) -> dict[str, str]:
        self.check_user(request)
        self.replies.append(reply)
        self.save_usage(reply.run_id)
        return {'task_id': f'resume-{reply.run_id}'}

    def get_result(self, request: Request, task_id: str) -> dict[str, Any]:
        self.check_user(request)
        run_id = task_id.removeprefix('resume-')
        if task_id == run_id:
            response = GraphResponse(
                run_id=run_id,
                gate=HumanGatePayload(
                    gate_kind='plan_approval',
                    interrupt_id=f'{run_id}:plan_approval:1',
                    message='Approve the plan?',
                ),
            )
        elif self.run_ids.index(run_id) + 1 in self.failing_runs:
            response = GraphResponse(
                run_id=run_id,
                final_response=RunResult(errors=[{'message': FAILURE_MESSAGE}]),
            )
        else:
            response = GraphResponse(
                run_id=run_id,
                final_response=RunResult(
                    result_parquet_url=f'{self.url}/download'
                ),
            )
        return {
            'state': 'SUCCESS',
            'result': response.model_dump(mode='json'),
            'error': None,
            'events': [],
        }

    def download(self) -> Response:
        buffer = BytesIO()
        fill_dataset().write_parquet(buffer)
        return Response(buffer.getvalue())

    def save_usage(self, run_id: str) -> None:
        """Save run_usage.json like the worker does when a run ends."""
        usage = RunUsageRecord(
            run_id=run_id,
            app_version='0.4.2',
            prompt_versions={'planner_system_prompt_version': '13'},
            run_ended=True,
            planning_trace_id=None,
            execution_trace_id=None,
            input_tokens=8000,
            output_tokens=900,
            unmeasured_calls=0,
            nodes={},
            cost_usd=0.53,
            llm_cost_usd=0.53,
            web_search_cost_usd=0.0,
            planning_cost_usd=0.41,
            execution_cost_usd=0.12,
            runtime_seconds=130.0,
            planning_runtime_seconds=90.5,
            execution_runtime_seconds=39.5,
        )
        address = f'{RECORDS_URI}/{USER_ID}/{run_id}/run_usage.json'
        self.store.files[address] = usage.model_dump_json().encode()
        tool_calls = [
            ToolCallRecord(
                position=1,
                turn=1,
                name='submit_plan',
                arguments={},
                status='accepted_plan',
            )
        ]
        address = f'{RECORDS_URI}/{USER_ID}/{run_id}/tool_calls.json'
        self.store.files[address] = TypeAdapter(list[ToolCallRecord]).dump_json(
            tool_calls
        )


@contextmanager
def serve(solantis: FakeSolantis) -> Iterator[None]:
    """Serve the fake API on a free local port and point the evals to it."""
    server = uvicorn.Server(
        uvicorn.Config(solantis.app, port=0, log_level='warning')
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, 'the fake API did not start'
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    solantis.url = f'http://127.0.0.1:{port}'
    try:
        with (
            patch.object(
                solantis_adapter.settings, 'eval_api_url', solantis.url
            ),
            patch.object(solantis_adapter, 'SECONDS_BETWEEN_POLLS', 0.01),
            patch.object(settings, 'eval_storage_uri', RECORDS_URI),
            patch.object(compare_langsmith_with_s3, 's3', solantis.store),
        ):
            yield
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def build_config(folder: Path, runs: int) -> EvalConfig:
    """Write the test case into a folder and read the evals' real config."""
    test_case_dir = folder / 'rental_listings' / 'v0'
    test_case_dir.mkdir(parents=True)
    (test_case_dir / 'rental_listings.parquet').write_bytes(
        DATASET.read_bytes()
    )
    (test_case_dir / 'surveyor_rent_log.parquet').write_bytes(
        SOURCE.read_bytes()
    )
    fill_dataset().write_parquet(test_case_dir / 'truth.parquet')
    (test_case_dir / 'test_case.yaml').write_text(
        'input: rental_listings.parquet\n'
        'truth: truth.parquet\n'
        'id_columns: [listing_id]\n'
        'sources: [surveyor_rent_log.parquet]\n'
    )
    config = load_config(BACKEND_DIR / 'evals' / 'config.yaml').model_copy(
        update={
            'test_cases': [str(test_case_dir)],
            'runs_per_test_case': runs,
            'results_dir': str(folder / 'results'),
            'system_version': 'test',
        }
    )
    return config


def test_one_run_goes_from_upload_to_scores() -> None:
    solantis = FakeSolantis(failing_runs=[])
    with tempfile.TemporaryDirectory() as folder, serve(solantis):
        result, _ = run_evaluation.evaluate_and_save_spending(
            build_config(Path(folder), runs=1)
        )
        run_files = list(Path(result.evaluation_dir).rglob('run.parquet'))
        assert len(run_files) == 1
        run = pl.read_parquet(run_files[0]).row(0, named=True)
    print('run.parquet:', run)

    assert solantis.uploads == [
        {
            'rental_listings.parquet': DATASET.read_bytes(),
            'surveyor_rent_log.parquet': SOURCE.read_bytes(),
        }
    ]
    run_id = solantis.run_ids[0]
    assert solantis.replies == [
        GateReply(
            run_id=run_id,
            interrupt_id=f'{run_id}:plan_approval:1',
            values={'decision': 'approve'},
        )
    ]
    assert run['errors'] == []
    assert run['passed'] is True
    assert run['correct_count'] == 4
    for score in ('accuracy', 'recall', 'non_destructiveness'):
        assert run[score] == 1.0, score
    extra_values = {
        name.removeprefix('adapter_metadata_'): value
        for name, value in run.items()
        if name.startswith('adapter_metadata_')
    }
    assert extra_values == {
        'run_id': run_id,
        'planning_cost_usd': 0.41,
        'planning_seconds': 90.5,
        'execution_cost_usd': 0.12,
        'execution_seconds': 39.5,
        'rejected_plans': 0,
    }


def test_a_failed_run_shows_its_reason_and_cost_and_the_next_run_starts() -> (
    None
):
    solantis = FakeSolantis(failing_runs=[1])
    with tempfile.TemporaryDirectory() as folder, serve(solantis):
        result, _ = run_evaluation.evaluate_and_save_spending(
            build_config(Path(folder), runs=2)
        )
        spending = run_evaluation.Spending.model_validate_json(
            (Path(result.evaluation_dir) / 'spending.json').read_text()
        )
    print('runs:', result.run_results_df.to_dicts())
    print('spending.json:', spending)

    failed, succeeded = result.run_results_df.to_dicts()
    assert failed['passed'] is False
    assert failed['accuracy'] is None
    assert solantis.run_ids[0] in failed['errors'][0]
    assert FAILURE_MESSAGE in failed['errors'][0]
    assert succeeded['errors'] == []
    assert succeeded['accuracy'] == 1.0

    assert [(run.run_id, run.cost_usd) for run in spending.runs] == [
        (solantis.run_ids[0], 0.53),
        (solantis.run_ids[1], 0.53),
    ]
    assert spending.total_cost_usd == 1.06


if __name__ == '__main__':
    test_one_run_goes_from_upload_to_scores()
    print('✅ One run goes from upload to scores')
    test_a_failed_run_shows_its_reason_and_cost_and_the_next_run_starts()
    print('✅ A failed run shows its reason and cost, and the next run starts')
