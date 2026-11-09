"""The LangGraph checkpointer that saves each run's graph state in Redis."""

from functools import lru_cache

from langgraph.checkpoint.redis import RedisSaver  # type: ignore

from solantis_mvp.redis.client import get_client
from solantis_mvp.redis.config import RedisSettings


def get_checkpointer(settings: RedisSettings) -> RedisSaver:
    """Return a RedisSaver checkpointer."""
    return _get_checkpointer(
        settings.redis_url,
        settings.redis_client_name,
        settings.max_connections,
        settings.decode_responses,
        settings.ttl_seconds,
        settings.refresh_on_read,
    )


@lru_cache(maxsize=1)
def _get_checkpointer(
    url: str,
    client_name: str,
    max_connections: int,
    decode_responses: bool,
    ttl_seconds: int,
    refresh_on_read: bool,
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
    saver.setup()  # call once to create indices
    return saver
