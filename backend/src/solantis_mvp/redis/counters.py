"""Counters of requests and runs per user and IP, for the API's rate limits."""

from solantis_mvp.redis.client import get_client
from solantis_mvp.redis.config import RedisSettings


def increment(settings: RedisSettings, key: str, window_seconds: int) -> int:
    """
    Increment a counter and return its new value.

    Creates the key with a TTL of window_seconds before incrementing, so
    every counter expires on its own and the next call starts a fresh
    window.

    Args:
        settings: Redis connection settings.
        key: Counter key.
        window_seconds: Lifetime of the counter in seconds.

    Returns:
        int: The counter's value after this increment.
    """
    client = get_client(settings)
    client.set(key, 0, nx=True, ex=window_seconds)
    return int(client.incr(key))  # type: ignore[arg-type]


def read(settings: RedisSettings, key: str) -> int:
    """
    Read a counter's current value.

    Args:
        settings: Redis connection settings.
        key: Counter key.

    Returns:
        int: The counter's value, or 0 once it has expired.
    """
    client = get_client(settings)
    value = client.get(key)
    return int(value) if value else 0  # type: ignore[arg-type]
