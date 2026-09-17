from celery import Celery

from solantis_mvp.config import Settings
from solantis_mvp.worker.constants import (
    CELERY_BROKER_POOL_LIMIT,
    CELERY_REDIS_MAX_CONNECTIONS,
    TTL_SECONDS,
)

settings = Settings()  # type: ignore[call-arg]

# TODO: Celery imports every module listed here at worker startup
# regardless of -Q, so both workers load each other's dependencies.
# Select this list per worker (WORKER_ROLE env var, or split app modules)
# so the sandbox worker stops importing the LangGraph/LangChain stack.
app = Celery(
    'solantis_mvp',
    broker=settings.broker_url,
    backend=settings.result_backend_url,
    include=[
        'solantis_mvp.worker.tasks.run_sample_graph',
        'solantis_mvp.worker.tasks.run_full_dataset_graph',
        'solantis_mvp.worker.tasks.execute_notebook',
        'solantis_mvp.worker.tasks.run_sql_query',
    ],
)

# set custom keys for Redis broker and result backend for easy querying and
# to eliminate (unlikely) namespace collisions.
# will look like: horizon:local:celery:broker: and horizon:local:celery:result:
prefix_base = f'{settings.app_env.value}:celery:'

app.conf.broker_transport_options = {
    'global_keyprefix': f'{prefix_base}broker:',
}
app.conf.result_backend_transport_options = {
    'global_keyprefix': f'{prefix_base}result:',
}

# route heavy / LLM-driven compute tasks to the dedicated 'sandbox'
# queue, consumed by a separate worker with its own resource limits.
# run_graph queue is the default queue.
app.conf.task_routes = {
    'execute_notebook': {'queue': 'sandbox'},
    'run_sql_query': {'queue': 'sandbox'},
}

# results expire after configured TTL for automatic cleanup
app.conf.result_expires = TTL_SECONDS

app.conf.broker_pool_limit = CELERY_BROKER_POOL_LIMIT
app.conf.redis_max_connections = CELERY_REDIS_MAX_CONNECTIONS
