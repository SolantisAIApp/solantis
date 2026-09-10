import logging
from datetime import datetime, timedelta, timezone

import redis
from fastapi import HTTPException

from solantis_mvp.api.config import settings
from solantis_mvp.redis import counters
from solantis_mvp.redis.config import RedisSettings

logger = logging.getLogger(__name__)

# counters live on the broker Redis; TTLs are set per key, so the
# client-level ttl_seconds is unused here
_redis_settings = RedisSettings(
    redis_url=settings.redis_broker_url,
    redis_client_name='rate-limit',
    ttl_seconds=0,
)

SECONDS_PER_MINUTE = 60

_UNAVAILABLE = 'Service temporarily unavailable. Please try again.'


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


def enforce(
    key: str,
    limit: int,
    message: str,
    window_seconds: int | None = None,
) -> None:
    """
    Reject a request once its counter has reached the limit.

    Counts the request against key when window_seconds is given,
    otherwise reads the counter without changing it.

    Args:
        key: Counter key.
        limit: Maximum allowed for this key.
        message: Detail string returned to the caller on rejection.
        window_seconds: Counter lifetime, or None to read only.

    Returns:
        None. Raises HTTPException 429 when the limit is reached, or
        503 when the counter store is unreachable.
    """
    try:
        if window_seconds is None:
            exceeded = counters.read(_redis_settings, key) >= limit
        else:
            exceeded = (
                counters.increment(_redis_settings, key, window_seconds) > limit
            )
    except redis.RedisError:
        # the broker is this same Redis, so the run could not be
        # queued either — fail closed with the broker's own status
        logger.warning('Rate limit store unavailable', exc_info=True)
        raise HTTPException(status_code=503, detail=_UNAVAILABLE)

    if exceeded:
        logger.info(f'🚦 ratelimit key={key} limit={limit} rejected=true')
        raise HTTPException(status_code=429, detail=message)


def count_daily(key: str, limit: int) -> None:
    """
    Increment a daily counter and log as it approaches its cap.

    Logs at half the cap and again at the cap. Never rejects: an
    unreachable store is logged and skipped.

    Args:
        key: Daily counter key.
        limit: Cap the counter is logged against.

    Returns:
        None.
    """
    try:
        count = counters.increment(
            _redis_settings, key, seconds_until_utc_midnight()
        )
    except redis.RedisError:
        logger.warning(f'Could not count run against {key}', exc_info=True)
        return

    if count >= limit:
        logger.warning(
            f'🚨 ratelimit key={key} count={count} limit={limit} exhausted=true'
        )
    elif count >= limit / 2:
        logger.warning(f'🚨 ratelimit key={key} count={count} limit={limit}')
