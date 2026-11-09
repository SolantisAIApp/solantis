"""Redis clients, one per settings, reused across calls."""

from functools import lru_cache
from typing import Literal

import redis

from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.redis.pool import get_pool


def get_client(settings: RedisSettings) -> redis.Redis:
    """Return a Redis client."""
    # return results as strings not bytes
    return _get_client(
        settings.redis_url,
        settings.redis_client_name,
        settings.max_connections,
        settings.decode_responses,
    )


# reuse client
@lru_cache(maxsize=8)
def _get_client(
    url: str,
    client_name: str,
    max_connections: int,
    decode_responses: Literal[True] | Literal[False],
) -> redis.Redis:
    pool = get_pool(url, client_name, max_connections)
    return redis.Redis(connection_pool=pool, decode_responses=decode_responses)
