"""A run's progress updates, saved in one Redis list per run."""

import logging
from typing import Any

import redis
from pydantic import ValidationError

from solantis_mvp.config import Settings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client
from solantis_mvp.schemas.run_event import (
    RUN_EVENT_DATA_MODELS,
    RunEvent,
    RunEventType,
)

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

    The data is checked against its type's model first. An update whose
    data does not fit, and a Redis failure, are only logged, since a
    missing update must never stop a run.

    Args:
        run_id: The run's id.
        event_type: What the update reports, e.g. 'planner_activity'.
        node: The graph node sending it, e.g. 'planner'.
        data: The update's content, e.g. {'text': 'Searching the web'}.

    Returns:
        None.
    """
    try:
        RUN_EVENT_DATA_MODELS[event_type].model_validate(data)
    except ValidationError as error:
        logger.warning(
            '⚠️ [run_events] update not saved run_id=%s type=%s error=%s',
            run_id,
            event_type,
            error,
        )
        return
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


def read_run_events(run_id: str, start_index: int) -> list[RunEvent]:
    """Read a run's progress updates from a position in its Redis list on.

    A Redis failure is only logged, since a missing update must never
    stop the page from getting the run's state.

    Args:
        run_id: The run's id.
        start_index: The position in the run's list of the first update to
            read, counted from 0 for the run's first update. The caller
            passes the number of updates it already has, so it gets only the
            new ones: with 42 updates already read, reading starts at the
            43rd. 0 reads all of the run's updates.

    Returns:
        The updates, oldest first; [] when there are none, when start_index
        is past the last update, or when Redis failed.
    """
    key = _build_run_events_key(run_id)
    try:
        # read from start_index to the list's last item, which is -1
        saved_events = get_client(settings.broker_redis_settings).lrange(
            key, start_index, -1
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
