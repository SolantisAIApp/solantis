from celery import Celery

from horizon_mvp.config import settings

# TESTING: Break CI with runtime error
_ = 1 / 0  # noqa: B018

app = Celery(
    'horizon_mvp',
    broker=settings.broker_url,
    backend=settings.result_backend_url,
    include=[
        'horizon_mvp.worker.tasks.run_graph'
    ],  # import task when worker starts
)

# set custom keys for Redis broker and result backend for easy querying and
# to eliminate (unlikely) namespace collisions.
# will look like: horizon:local:celery:broker: and horizon:local:celery:result:
_prefix_base = f'{settings.app_env.value}:celery:'

app.conf.broker_transport_options = {
    'global_keyprefix': f'{_prefix_base}broker:',
}
app.conf.result_backend_transport_options = {
    'global_keyprefix': f'{_prefix_base}result:',
}

# results expire after configured TTL for automatic cleanup
app.conf.result_expires = settings.celery_result_ttl_seconds

# TODO: REMOVE THIS COMMENT TO TEST CI FOR CELERY CODE
