"""Counters of requests and runs per user and IP, for the API's rate limits."""

from dataclasses import dataclass
from typing import Optional

from solantis_mvp.redis.client import get_client
from solantis_mvp.redis.config import RedisSettings


@dataclass(frozen=True)
class CounterCall:
    """One counter to increment, or only read.

    `window_seconds` is the counter's lifetime when it is incremented, or
    None to read it without changing it.
    """

    key: str
    window_seconds: Optional[int]


def run_counter_calls(
    settings: RedisSettings, calls: list[CounterCall]
) -> list[int]:
    """Increment or read several counters in one round trip to Redis.

    A counter that is incremented is created with a TTL of its window
    first, so every counter expires on its own and the next call starts a
    fresh window.

    Args:
        settings: Redis connection settings.
        calls: The counters, in order.

    Returns:
        Each counter's value after its call, in the order of the calls; 0
        for a read counter that has expired.
    """
    pipeline = get_client(settings).pipeline(transaction=False)
    for call in calls:
        if call.window_seconds is None:
            pipeline.get(call.key)
        else:
            pipeline.set(call.key, 0, nx=True, ex=call.window_seconds)
            pipeline.incr(call.key)
    replies = iter(pipeline.execute())
    values = []
    for call in calls:
        # an increment answers its SET first, whose reply is not needed
        if call.window_seconds is not None:
            next(replies)
        value = next(replies)
        values.append(int(value) if value else 0)
    return values
