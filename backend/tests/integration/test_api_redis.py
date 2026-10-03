"""FastAPI integration test - verifies Redis communication works.

This test is only run in CI and never deployed to production.
"""

import time
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from solantis_mvp.api.main import app
from solantis_mvp.worker.celery_app import app as celery_app


def _store_state(task_id: str, state: str, result: Any | None = None) -> None:
    """Pre-populate Redis with a Celery task state under task_id."""
    celery_app.backend.store_result(task_id, result, state)


def test_enqueue_happy() -> None:
    """POST /tasks/enqueue stores a task id and result is pollable
    via GET /tasks/result/{task_id}."""

    def mock_upload(*_args, **_kwargs):
        return 's3://fake-bucket/fake-key'

    def mock_send_task(_task_name, **kwargs):
        task_id = kwargs.get('task_id', 'test-task-id-123')
        _store_state(task_id, 'SUCCESS', {'output_s3_key': 's3://fake/output'})

        class FakeAsyncResult:
            def __init__(self):
                self.task_id = task_id

        return FakeAsyncResult()

    with (
        patch(
            'solantis_mvp.api.routes.tasks.upload_raw_to_s3',
            side_effect=mock_upload,
        ),
        patch(
            'solantis_mvp.api.routes.tasks.celery_app.send_task',
            side_effect=mock_send_task,
        ),
    ):
        client = TestClient(app)

        files = [
            ('target_file', ('target.csv', b'col1,col2\n1,2', 'text/csv')),
            ('source_files', ('source.csv', b'col1,col2\n3,4', 'text/csv')),
        ]
        response = client.post('/tasks/enqueue', files=files)
        assert response.status_code == 202, (
            f'Expected 202, got {response.status_code}'
        )
        task_id = response.json()['task_id']
        print(f'✅ enqueue submitted: {task_id}')

        # poll for result
        deadline = time.time() + 10
        while time.time() < deadline:
            poll = client.get(f'/tasks/result/{task_id}')
            assert poll.status_code == 200
            payload = poll.json()
            if payload['state'] == 'SUCCESS':
                assert payload['result']['output_s3_key'] == 's3://fake/output'
                print('✅ test_enqueue_happy passed')
                return
            time.sleep(0.5)

        raise TimeoutError('Enqueue task did not complete within timeout')


if __name__ == '__main__':
    test_enqueue_happy()
    print('\n✅ All API Redis integration tests passed')
