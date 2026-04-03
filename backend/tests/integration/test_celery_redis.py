"""Celery integration test - verifies Redis communication works.

This test is only run in CI and never deployed to production.
"""

from solantis_mvp.worker.celery_app import app


@app.task(name='ci_health_check')
def ci_health_check(message: str = 'ping') -> dict:
    """Minimal test task for CI integration testing."""
    return {'status': 'healthy', 'message': message}


def run_test():
    """Submit task and verify round-trip through Redis."""
    # Submit task to Redis queue
    result = ci_health_check.delay('test_message')
    print(f'✅ Task submitted: {result.id}')

    # Wait for result from Redis backend (10 second timeout)
    output = result.get(timeout=10)
    print(f'✅ Task completed: {output}')

    # Verify result
    assert output['status'] == 'healthy', f'Expected healthy, got {output}'
    assert output['message'] == 'test_message', (
        f'Expected test_message, got {output["message"]}'
    )

    print('✅ Integration test passed!')


if __name__ == '__main__':
    run_test()
