"""FastAPI integration test - verifies Redis communication works.

This test is only run in CI and never deployed to production.
"""

import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from solantis_mvp.api.main import app


def run_test():
    """Test that FastAPI can:
    1. Accept task submission via /tasks/enqueue
    2. Write task ID to Redis
    3. Read task result from Redis via /tasks/result/{task_id}

    Follows the pattern from test_celery_redis.py
    """

    # Mock S3 upload to avoid AWS dependency
    def mock_upload(*args, **kwargs):
        return 's3://fake-bucket/fake-key'

    # Mock Celery task to immediately succeed
    def mock_send_task(task_name, **kwargs):
        """Mock celery_app.send_task to store result in Redis immediately."""
        task_id = kwargs.get('task_id', 'test-task-id-123')

        # Store success result in Redis backend
        from solantis_mvp.worker.celery_app import app as celery_app

        backend = celery_app.backend
        backend.store_result(
            task_id, {'output_s3_key': 's3://fake/output'}, 'SUCCESS'
        )

        # Return a mock AsyncResult-like object
        class FakeAsyncResult:
            def __init__(self):
                self.task_id = task_id

        return FakeAsyncResult()

    # Apply mocks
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
        # Create test client
        client = TestClient(app)

        # Create fake CSV files
        files = [
            ('target_file', ('target.csv', b'col1,col2\n1,2', 'text/csv')),
            (
                'source_files',
                ('source.csv', b'col1,col2\n3,4', 'text/csv'),
            ),
        ]

        # Submit task via API
        response = client.post('/tasks/enqueue', files=files)
        assert response.status_code == 202, (
            f'Expected 202, got {response.status_code}'
        )
        data = response.json()
        task_id = data['task_id']
        print(f'✅ Task submitted: {task_id}')

        # Poll for result (with timeout like Celery test)
        max_wait = 10
        start = time.time()

        while time.time() - start < max_wait:
            response = client.get(f'/tasks/result/{task_id}')
            assert response.status_code == 200, (
                f'Expected 200, got {response.status_code}'
            )
            result = response.json()

            if result['state'] == 'SUCCESS':
                assert result['result']['output_s3_key'] == 's3://fake/output'
                print('✅ API Redis integration test passed')
                return

            time.sleep(0.5)

        raise TimeoutError('Task did not complete within timeout')


if __name__ == '__main__':
    run_test()
