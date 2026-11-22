"""The LangGraph checkpointer that saves each run's graph state in Redis."""

from functools import lru_cache
from typing import Any, get_args

from langgraph.checkpoint.redis import RedisSaver  # type: ignore
from langgraph.checkpoint.redis.jsonplus_redis import (  # type: ignore
    JsonPlusRedisSerializer,
)
from pydantic import BaseModel

from solantis_mvp.redis.client import get_client
from solantis_mvp.redis.config import RedisSettings


def get_checkpointer(
    settings: RedisSettings, state_classes: tuple[type[BaseModel], ...]
) -> RedisSaver:
    """Return a RedisSaver checkpointer that reads back the given states.

    Args:
        settings: The Redis connection and TTL settings.
        state_classes: The graph's state classes, e.g. (RunState,
            StepState). The checkpointer rebuilds these and every pydantic
            class their fields hold, and leaves any other saved class as
            plain data.

    Returns:
        The checkpointer, one per worker process.
    """
    return _get_checkpointer(
        settings.redis_url,
        settings.redis_client_name,
        settings.max_connections,
        settings.decode_responses,
        settings.ttl_seconds,
        settings.refresh_on_read,
        state_classes,
    )


def find_model_classes(
    state_classes: tuple[type[BaseModel], ...],
) -> set[type[BaseModel]]:
    """Find the state classes and every pydantic class their fields hold.

    Args:
        state_classes: The graph's state classes, e.g. (RunState,).

    Returns:
        The classes, e.g. {RunState, Report, ReportColumn} when RunState
        has a field report: Optional[Report] and Report has a field
        columns: list[ReportColumn].
    """
    found: set[type[BaseModel]] = set()
    to_check: list[Any] = list(state_classes)
    while to_check:
        current = to_check.pop()
        if isinstance(current, type) and issubclass(current, BaseModel):
            if current not in found:
                found.add(current)
                to_check.extend(
                    field.annotation for field in current.model_fields.values()
                )
        else:
            # get_args unpacks a field type into the types inside it, e.g.
            # Optional[list[Report]] into list[Report] and None
            to_check.extend(get_args(current))
    return found


@lru_cache(maxsize=1)
def _get_checkpointer(
    url: str,
    client_name: str,
    max_connections: int,
    decode_responses: bool,
    ttl_seconds: int,
    refresh_on_read: bool,
    state_classes: tuple[type[BaseModel], ...],
) -> RedisSaver:
    client = get_client(
        RedisSettings(
            redis_url=url,
            redis_client_name=client_name,
            max_connections=max_connections,
            decode_responses=decode_responses,
            ttl_seconds=ttl_seconds,
            refresh_on_read=refresh_on_read,
        )
    )

    # convert seconds to minutes for RedisSaver (RedisSaver expects minutes)
    ttl_minutes = ttl_seconds // 60  # pass integer of minutes
    # construct ttl config for RedisSaver checkpointer
    ttl_cfg = {'default_ttl': ttl_minutes, 'refresh_on_read': refresh_on_read}

    # construct instance of RedisSaver with config
    saver = RedisSaver(redis_client=client, ttl=ttl_cfg)
    # JsonPlusRedisSerializer saves the graph state to Redis as JSON and
    # loads it back; it only rebuilds the classes in allowed_json_modules
    allowed_class_paths = []
    for model_class in find_model_classes(state_classes):
        module_path = model_class.__module__.split('.')
        allowed_class_paths.append(tuple(module_path + [model_class.__name__]))
    saver.serde = JsonPlusRedisSerializer(
        allowed_json_modules=allowed_class_paths
    )
    saver.setup()  # call once to create indices
    return saver
