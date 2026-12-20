import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import redis
from fastapi import HTTPException

from solantis_mvp.api.config import settings
from solantis_mvp.redis import counters
from solantis_mvp.redis.config import RedisSettings
from solantis_mvp.redis.counters import CounterCall

logger = logging.getLogger(__name__)

# counters live on the broker Redis; TTLs are set per key, so the
# client-level ttl_seconds is unused here
_redis_settings = RedisSettings(
    redis_url=settings.redis_broker_url,
    redis_client_name='rate-limit',
    ttl_seconds=0,
)

SECONDS_PER_MINUTE = 60

UNAVAILABLE_MESSAGE = 'Service temporarily unavailable. Please try again.'


def build_key(*parts: str) -> str:
    """
    Build a namespaced counter key.

    Args:
        *parts: Key segments, e.g. ('ip', '1.2.3.4', 'minute').

    Returns:
        str: The full key, e.g. 'prod:ratelimit:ip:1.2.3.4:minute'.
    """
    return ':'.join((settings.app_env.value, 'ratelimit', *parts))


def seconds_until_utc_midnight() -> int:
    """
    Measure the time left in the current UTC day.

    Anchoring daily counters to midnight UTC rolls every one of them
    over at the same moment.

    Returns:
        int: Seconds until midnight UTC, at least 1.
    """
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return max(1, int((tomorrow - now).total_seconds()))


@dataclass(frozen=True)
class LimitCheck:
    """One limit a request must be under.

    The request is counted against `key` when `window_seconds` is given;
    otherwise the counter is only read, e.g. a daily cap of accepted runs.
    """

    key: str
    limit: int
    message: str
    window_seconds: int | None = None


def enforce(checks: list[LimitCheck]) -> None:
    """
    Reject a request once one of its counters has reached its limit.

    Runs every check in one round trip to Redis, so a request is counted
    against all its counted limits, also when an earlier one rejects it.
    The first check over its limit gives the rejection.

    Args:
        checks: The limits, in the order they are judged.

    Returns:
        None. Raises HTTPException 429 when a limit is reached, or 503
        when the counter store is unreachable.
    """
    try:
        values = counters.run_counter_calls(
            _redis_settings,
            [CounterCall(check.key, check.window_seconds) for check in checks],
        )
    except redis.RedisError:
        # the broker is this same Redis, so the run could not be
        # queued either — fail closed with the broker's own status
        logger.warning('Rate limit store unavailable', exc_info=True)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MESSAGE)

    for check, value in zip(checks, values):
        # a counted request is over once it passes the limit, a read
        # counter once it reaches it
        exceeded = (
            value > check.limit
            if check.window_seconds is not None
            else value >= check.limit
        )
        if exceeded:
            logger.info(
                f'🚦 ratelimit key={check.key} limit={check.limit} '
                'rejected=true'
            )
            raise HTTPException(status_code=429, detail=check.message)


def count_daily(caps: list[tuple[str, int]]) -> None:
    """
    Increment daily counters and log each as it approaches its cap.

    Counts all of them in one round trip to Redis. Logs at half the cap
    and again at the cap. Never rejects: an unreachable store is logged
    and skipped.

    Args:
        caps: Each daily counter key with the cap it is logged against.

    Returns:
        None.
    """
    window_seconds = seconds_until_utc_midnight()
    try:
        counts = counters.run_counter_calls(
            _redis_settings,
            [CounterCall(key, window_seconds) for key, _ in caps],
        )
    except redis.RedisError:
        logger.warning('Could not count the run', exc_info=True)
        return

    for (key, limit), count in zip(caps, counts):
        if count >= limit:
            logger.warning(
                f'🚨 ratelimit key={key} count={count} limit={limit} '
                'exhausted=true'
            )
        elif count >= limit / 2:
            logger.warning(
                f'🚨 ratelimit key={key} count={count} limit={limit}'
            )
