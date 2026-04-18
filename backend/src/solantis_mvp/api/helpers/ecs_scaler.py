import logging

import boto3  # type: ignore[import-untyped]
import redis

from solantis_mvp.api.config import settings
from solantis_mvp.config import Env

logger = logging.getLogger(__name__)


def ensure_workers_running() -> None:
    """Scale up both worker ECS services if at 0. No-op when APP_ENV != prod."""
    if settings.app_env != Env.prod:
        return
    if (
        not settings.ecs_cluster
        or not settings.ecs_graph_service
        or not settings.ecs_notebook_service
    ):
        return
    # get ECS client
    ecs = boto3.client('ecs', region_name=settings.aws_region)

    # scale up both services to 1 task if at 0 tasks
    for service_name in [
        settings.ecs_graph_service,
        settings.ecs_notebook_service,
    ]:
        resp = ecs.describe_services(
            cluster=settings.ecs_cluster, services=[service_name]
        )
        desired = resp['services'][0]['desiredCount']
        if desired == 0:
            # update_service sets the new desired count — ECS will launch
            # a new task to reach the target
            logger.info(f'Scaling up {service_name} to 1')
            ecs.update_service(
                cluster=settings.ecs_cluster,
                service=service_name,
                desiredCount=1,
            )


def scale_down_if_idle() -> dict[str, str]:
    """Scale both worker services to 0 if queues empty and no tasks running.

    Returns a dict describing the action taken.
    """
    if settings.app_env != Env.prod:
        return {'action': 'skipped', 'reason': 'not prod'}
    if (
        not settings.ecs_cluster
        or not settings.ecs_graph_service
        or not settings.ecs_notebook_service
    ):
        return {'action': 'skipped', 'reason': 'ECS config not set'}

    # LLEN returns the length of the Redis list at the given key.
    # Celery uses Redis lists as queues, prefixed with the
    # global_keyprefix configured in celery_app.py.
    redis_client = redis.Redis.from_url(settings.redis_broker_url)
    prefix = f'{settings.app_env.value}:celery:broker:'
    celery_queue_len = redis_client.llen(f'{prefix}celery')
    notebook_queue_len = redis_client.llen(f'{prefix}notebook')

    if celery_queue_len > 0 or notebook_queue_len > 0:
        return {
            'action': 'skipped',
            'reason': (
                f'queues not empty (celery={celery_queue_len}, '
                f'notebook={notebook_queue_len})'
            ),
        }

    # lazy import: celery_app imports worker modules that are heavy and
    # not needed at API startup — only import when we actually need to
    # inspect worker state
    from solantis_mvp.worker.celery_app import app as celery_app

    # inspect() returns a remote control interface that sends broadcast
    # commands to all connected workers. active() returns a dict mapping
    # worker name → list of currently executing tasks, or None if no
    # workers are connected.
    inspector = celery_app.control.inspect()
    active = inspector.active()
    if active:
        active_count = sum(len(tasks) for tasks in active.values())
        if active_count > 0:
            return {
                'action': 'skipped',
                'reason': f'{active_count} task(s) still running',
            }

    # if no tasks are in the queue and no workers are running, scale both
    # worker services to 0 tasks
    ecs = boto3.client('ecs', region_name=settings.aws_region)
    for service_name in [
        settings.ecs_graph_service,
        settings.ecs_notebook_service,
    ]:
        logger.info(f'Scaling down {service_name} to 0')
        ecs.update_service(
            cluster=settings.ecs_cluster,
            service=service_name,
            desiredCount=0,
        )

    return {'action': 'scaled_down'}
