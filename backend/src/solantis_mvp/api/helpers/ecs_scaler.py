import functools
import logging
from typing import Any

import boto3  # type: ignore[import-untyped]
import redis

from solantis_mvp.api.config import settings
from solantis_mvp.config import Env
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis import paused_runs
from solantis_mvp.redis.client import get_client

logger = logging.getLogger(__name__)

# 15 minutes, how long the input page opened note lives, so a scale-down
# check while a user picks their files leaves the workers running
INPUT_PAGE_OPENED_NOTE_SECONDS = 900
# 1 hour. A run counts as recently paused when it stopped at a gate within
# this time, enough to review a plan and short enough that an abandoned
# plan costs little in workers
RECENT_PAUSE_SECONDS = 3600


def _build_input_page_opened_key() -> str:
    """Build the Redis key of the input page opened note.

    Returns:
        The key, e.g. 'prod:input_page_opened'.
    """
    return f'{settings.app_env.value}:input_page_opened'


def write_input_page_opened_note() -> None:
    """Write the note into Redis that a user just opened the input page.

    The note only records the visit and expires by itself. `POST
    /tasks/wake-workers` writes it, and `scale_down_if_idle` reads it.
    """
    get_client(settings.broker_redis_settings).set(
        _build_input_page_opened_key(), 1, ex=INPUT_PAGE_OPENED_NOTE_SECONDS
    )


def _check_if_workers_still_needed(redis_client: redis.Redis) -> str | None:
    """Check Redis for a recent user visit or recently paused run.

    Called by `scale_down_if_idle`, which stops the workers only when this
    returns None. Two records count, the input page opened note written by
    the API, and the paused-run marker the graph worker writes when a run
    stops at a gate.

    Args:
        redis_client: A client of the broker Redis.

    Returns:
        Why the workers are still needed, e.g. 'a run paused at a gate
        recently', or None when neither record is there.
    """
    if redis_client.exists(_build_input_page_opened_key()):
        return 'a user opened the input page recently'

    # a paused-run marker starts with TTL_SECONDS to live, so one with more
    # than this left was written within the last RECENT_PAUSE_SECONDS
    min_seconds_left_of_recent_pause = TTL_SECONDS - RECENT_PAUSE_SECONDS
    # the key with * in place of the run id, which matches the paused-run
    # marker of every run, e.g. 'prod:paused_run:*'
    paused_run_key_pattern = paused_runs.build_key(settings.app_env.value, '*')
    for paused_run_key in redis_client.scan_iter(match=paused_run_key_pattern):
        if redis_client.ttl(paused_run_key) > min_seconds_left_of_recent_pause:
            return 'a run paused at a gate recently'
    return None


@functools.cache
def _get_ecs_client() -> Any:
    """Create the ECS client once per process and reuse it after.

    boto3 clients are thread-safe, so every request can share it.

    Returns:
        The ECS client for the configured region.
    """
    return boto3.client('ecs', region_name=settings.aws_region)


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
    ecs = _get_ecs_client()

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
    reason_workers_needed = _check_if_workers_still_needed(redis_client)
    if reason_workers_needed:
        return {'action': 'skipped', 'reason': reason_workers_needed}

    prefix = f'{settings.app_env.value}:celery:broker:'
    celery_queue_len = redis_client.llen(f'{prefix}celery')
    sandbox_queue_len = redis_client.llen(f'{prefix}sandbox')

    if celery_queue_len > 0 or sandbox_queue_len > 0:
        return {
            'action': 'skipped',
            'reason': (
                f'queues not empty (celery={celery_queue_len}, '
                f'sandbox={sandbox_queue_len})'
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
    ecs = _get_ecs_client()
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
