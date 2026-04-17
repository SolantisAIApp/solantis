"""Notebook worker integration test — verifies task routing to the
'notebook' queue works via Redis.

This test is only run in CI and never deployed to production.
"""

from solantis_mvp.worker.celery_app import app


@app.task(name='ci_notebook_health_check', queue='notebook')
def ci_notebook_health_check(message: str = 'ping') -> dict:
    """Minimal test task routed to the notebook queue."""
    return {'status': 'healthy', 'queue': 'notebook', 'message': message}


def run_test():
    """Submit task to the notebook queue and verify round-trip."""
    result = ci_notebook_health_check.delay('notebook_test')
    print(f'✅ Notebook task submitted: {result.id}')

    output = result.get(timeout=10)
    print(f'✅ Notebook task completed: {output}')

    assert output['status'] == 'healthy', f'Expected healthy, got {output}'
    assert output['queue'] == 'notebook', (
        f'Expected notebook queue, got {output["queue"]}'
    )
    assert output['message'] == 'notebook_test', (
        f'Expected notebook_test, got {output["message"]}'
    )

    print('✅ Notebook worker integration test passed!')


if __name__ == '__main__':
    run_test()
