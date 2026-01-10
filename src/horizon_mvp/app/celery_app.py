from celery import Celery

from horizon_mvp.config import settings

app = Celery(
    'horizon_mvp',
    broker=settings.broker_url,
    backend=settings.result_backend_url,
    include=[
        'horizon_mvp.app.tasks.run_graph'
    ],  # import task when worker starts
)

# results expire after 24 hours for automatic cleanup
app.conf.result_expires = 86400
