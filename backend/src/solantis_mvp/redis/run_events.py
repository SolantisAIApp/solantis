"""A run's progress updates, saved in one Redis list per run."""

import logging
from typing import Any

import redis

from solantis_mvp.config import Settings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client
from solantis_mvp.schemas.run_event import RunEvent, RunEventType

logger = logging.getLogger(__name__)

settings = Settings()  # type: ignore[call-arg]


def _build_run_events_key(run_id: str) -> str:
    """Build the key of the Redis list holding a run's progress updates.

    Args:
        run_id: The run's id.

    Returns:
        The key, e.g. 'prod:run:{run_id}:events'.
    """
    return f'{settings.app_env.value}:run:{run_id}:events'


def add_run_event(
    run_id: str,
    event_type: RunEventType,
    node: str,
    data: dict[str, Any],
) -> None:
    """Add one progress update to the end of a run's Redis list.

    A Redis failure is only logged, since a missing update must never
    stop a run.

    Args:
        run_id: The run's id.
        event_type: What the update reports, e.g. 'planner_activity'.
        node: The graph node sending it, e.g. 'planner'.
        data: The update's content, e.g. {'text': 'Searching the web'}.

    Returns:
        None.
    """
    key = _build_run_events_key(run_id)
    event = RunEvent(type=event_type, node=node, data=data)
    try:
        # queue the next two commands, so Redis runs them together and a
        # list can never end up without an expiry
        pipeline = get_client(settings.broker_redis_settings).pipeline()
        # add the update as JSON to the end of the list; Redis creates the
        # list on a run's first update
        pipeline.rpush(key, event.model_dump_json())
        # restart the list's expiry, so Redis deletes it TTL_SECONDS after
        # the run's last update
        pipeline.expire(key, TTL_SECONDS)
        # send the two queued commands to Redis
        pipeline.execute()
    except redis.RedisError as error:
        logger.warning(
            '⚠️ [run_events] update not saved run_id=%s type=%s error=%s',
            run_id,
            event_type,
            error,
        )


def read_latest_run_events(run_id: str, max_events: int) -> list[RunEvent]:
    """Read a run's newest progress updates from its Redis list.

    A Redis failure is only logged, since a missing update must never
    stop the page from getting the run's state.

    Args:
        run_id: The run's id.
        max_events: The most updates to read, e.g. 30.

    Returns:
        The updates, oldest first; [] when there are none or Redis failed.
    """
    key = _build_run_events_key(run_id)
    try:
        # read the last max_events items of the list, oldest first; -1
        # is the list's last item
        saved_events = get_client(settings.broker_redis_settings).lrange(
            key, -max_events, -1
        )
    except redis.RedisError as error:
        logger.warning(
            '⚠️ [run_events] updates not read run_id=%s error=%s',
            run_id,
            error,
        )
        return []
    return [
        RunEvent.model_validate_json(saved_event)
        for saved_event in saved_events  # type: ignore[union-attr]
    ]
