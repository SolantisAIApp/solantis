"""FastAPI integration test - verifies Redis communication works.

This test is only run in CI and never deployed to production.
"""

import time
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from solantis_mvp.api.main import app
from solantis_mvp.worker.celery_app import app as celery_app

# fake SampleRunResult payload pre-stored in Redis to back the
# /tasks/approve-sample tests. shape mirrors what the sample graph
# writes to the result backend
_FAKE_SAMPLE_PAYLOAD = {
    'final_response': {
        'preview': None,
        'text_summary_md': None,
        'run_stats': None,
        'errors': None,
        'run_id': 'fake-run-id',
        'user_id': 'fake-user',
        'plan': None,
        'step_notebooks': None,
        'full_dataset_uri': 's3://fake-bucket/full.csv',
        'sources_metadata': None,
        'marker_classification': None,
    },
    'run_id': 'fake-run-id',
}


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


def test_approve_sample_happy() -> None:
    """POST /tasks/approve-sample on a SUCCESS sample returns a new
    full-run task_id and forwards the right kwargs to Celery."""
    sample_task_id = 'sample-task-happy'
    _store_state(sample_task_id, 'SUCCESS', _FAKE_SAMPLE_PAYLOAD)

    captured: dict[str, Any] = {}

    def mock_send_task(task_name, **kwargs):
        captured['task_name'] = task_name
        captured['kwargs'] = kwargs.get('kwargs')
        full_task_id = 'full-task-happy'

        class FakeAsyncResult:
            def __init__(self):
                self.task_id = full_task_id

        return FakeAsyncResult()

    with patch(
        'solantis_mvp.api.routes.tasks.celery_app.send_task',
        side_effect=mock_send_task,
    ):
        client = TestClient(app)
        response = client.post(
            '/tasks/approve-sample',
            json={
                'task_id': sample_task_id,
                'confidence_threshold': 0.7,
            },
        )

    assert response.status_code == 202, (
        f'Expected 202, got {response.status_code}: {response.text}'
    )
    assert response.json() == {'task_id': 'full-task-happy'}
    assert captured['task_name'] == 'run_full_dataset_imputation'
    assert captured['kwargs'] == {
        'task_id': sample_task_id,
        'confidence_threshold': 0.7,
    }
    print('✅ test_approve_sample_happy passed')


def test_approve_sample_threshold_422() -> None:
    """confidence_threshold outside [0, 1] is rejected by Pydantic."""
    sample_task_id = 'sample-task-bad-threshold'
    _store_state(sample_task_id, 'SUCCESS', _FAKE_SAMPLE_PAYLOAD)

    client = TestClient(app)
    response = client.post(
        '/tasks/approve-sample',
        json={'task_id': sample_task_id, 'confidence_threshold': 1.5},
    )
    assert response.status_code == 422, (
        f'Expected 422, got {response.status_code}: {response.text}'
    )
    print('✅ test_approve_sample_threshold_422 passed')


def test_approve_sample_extra_field_422() -> None:
    """Unknown fields in the body are rejected by extra='forbid'."""
    sample_task_id = 'sample-task-extra-field'
    _store_state(sample_task_id, 'SUCCESS', _FAKE_SAMPLE_PAYLOAD)

    client = TestClient(app)
    response = client.post(
        '/tasks/approve-sample',
        json={
            'task_id': sample_task_id,
            'confidenceThreshold': 0.5,  # camelCase typo
        },
    )
    assert response.status_code == 422, (
        f'Expected 422, got {response.status_code}: {response.text}'
    )
    print('✅ test_approve_sample_extra_field_422 passed')


def test_approve_sample_pending_404() -> None:
    """Unknown sample task_id (PENDING in Redis) → 404."""
    client = TestClient(app)
    response = client.post(
        '/tasks/approve-sample',
        json={'task_id': 'never-existed-uuid', 'confidence_threshold': None},
    )
    assert response.status_code == 404, (
        f'Expected 404, got {response.status_code}: {response.text}'
    )
    print('✅ test_approve_sample_pending_404 passed')


def test_approve_sample_failure_400() -> None:
    """Sample run in FAILURE state → 400."""
    sample_task_id = 'sample-task-failed'
    _store_state(sample_task_id, 'FAILURE')

    client = TestClient(app)
    response = client.post(
        '/tasks/approve-sample',
        json={'task_id': sample_task_id},
    )
    assert response.status_code == 400, (
        f'Expected 400, got {response.status_code}: {response.text}'
    )
    print('✅ test_approve_sample_failure_400 passed')


def test_approve_sample_started_400() -> None:
    """Sample run still in STARTED state → 400."""
    sample_task_id = 'sample-task-running'
    _store_state(sample_task_id, 'STARTED')

    client = TestClient(app)
    response = client.post(
        '/tasks/approve-sample',
        json={'task_id': sample_task_id},
    )
    assert response.status_code == 400, (
        f'Expected 400, got {response.status_code}: {response.text}'
    )
    print('✅ test_approve_sample_started_400 passed')


if __name__ == '__main__':
    test_enqueue_happy()
    test_approve_sample_happy()
    test_approve_sample_threshold_422()
    test_approve_sample_extra_field_422()
    test_approve_sample_pending_404()
    test_approve_sample_failure_400()
    test_approve_sample_started_400()
    print('\n✅ All API Redis integration tests passed')
