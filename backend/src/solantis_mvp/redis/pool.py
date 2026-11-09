"""Redis connection pools, one per process for each URL."""

from functools import lru_cache

import redis


@lru_cache()
def get_pool(
    url: str, client_name: str, max_connections: int
) -> redis.ConnectionPool:
    """Return a connection connectionpool for the Redis client."""
    # open one pool per process
    return redis.ConnectionPool.from_url(
        url, client_name=client_name, max_connections=max_connections
    )
