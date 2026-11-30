"""Which run a resume task belongs to, saved in Redis.

A run's first task uses the run id as its task id. A task that continues a
paused run gets a new id, so this link leads from that id back to the run.
"""

import logging

import redis

from solantis_mvp.config import Settings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client

logger = logging.getLogger(__name__)

settings = Settings()  # type: ignore[call-arg]


def _build_task_run_key(task_id: str) -> str:
    """Build the Redis key that holds the run id of a resume task.

    Args:
        task_id: The resume task's id.

    Returns:
        The key, e.g. 'prod:task_run:{task_id}'.
    """
    return f'{settings.app_env.value}:task_run:{task_id}'


def write_task_run(task_id: str, run_id: str) -> None:
    """Save which run a resume task belongs to.

    A Redis failure is only logged, since the run goes on without the link
    and only its progress stops showing.

    Args:
        task_id: The resume task's id.
        run_id: The id of the run it continues.

    Returns:
        None.
    """
    try:
        # save the run id under the task's key for 24 hours, e.g. the key
        # 'prod:task_run:{task_id}' with the value '{run_id}'; the task id is
        # the new Celery task's, the run id comes from the frontend's reply
        get_client(settings.broker_redis_settings).set(
            _build_task_run_key(task_id), run_id, ex=TTL_SECONDS
        )
    except redis.RedisError as error:
        logger.warning(
            '⚠️ [task_runs] link not saved task_id=%s error=%s', task_id, error
        )


def read_run_id_of_task(task_id: str) -> str | None:
    """Read which run a resume task belongs to.

    Args:
        task_id: The id of the task being polled.

    Returns:
        The run id, or None for a run's first task, whose id is the run id,
        and when Redis failed.
    """
    try:
        saved_run_id = get_client(settings.broker_redis_settings).get(
            _build_task_run_key(task_id)
        )
    except redis.RedisError as error:
        logger.warning(
            '⚠️ [task_runs] link not read task_id=%s error=%s', task_id, error
        )
        return None
    # this Redis client returns saved text as bytes
    return saved_run_id.decode() if saved_run_id else None  # type: ignore
