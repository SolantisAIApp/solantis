"""A short lock per user in Redis while the API starts one of their runs."""

from solantis_mvp.config import Settings
from solantis_mvp.redis.client import get_client

settings = Settings()  # type: ignore[call-arg]

# how long a user's lock lives: longer than an upload and the page change to
# planning, so a second click in that time starts no second run, and short
# enough that a user who goes back can start a new run soon
ENQUEUE_LOCK_SECONDS = 10


def _build_enqueue_lock_key(user_id: str) -> str:
    """Build the Redis key of a user's lock.

    Args:
        user_id: The user's id.

    Returns:
        The key, e.g. 'prod:enqueue_lock:{user_id}'.
    """
    return f'{settings.app_env.value}:enqueue_lock:{user_id}'


def acquire_enqueue_lock(user_id: str) -> bool:
    """Take a user's lock, unless the API is already starting their run.

    Args:
        user_id: The user's id.

    Returns:
        True when this call took the lock, False when it was already held.

    Raises:
        redis.RedisError: When Redis fails.
    """
    acquired = bool(
        get_client(settings.broker_redis_settings).set(
            _build_enqueue_lock_key(user_id),
            1,
            nx=True,
            ex=ENQUEUE_LOCK_SECONDS,
        )
    )
    return acquired


def release_enqueue_lock(user_id: str) -> None:
    """Free a user's lock, so a request that failed can be sent again.

    Args:
        user_id: The user's id.

    Returns:
        None.

    Raises:
        redis.RedisError: When Redis fails.
    """
    get_client(settings.broker_redis_settings).delete(
        _build_enqueue_lock_key(user_id)
    )
