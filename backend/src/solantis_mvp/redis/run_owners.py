"""Which user started a run, saved in Redis so only they can poll it."""

from solantis_mvp.config import Settings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client

settings = Settings()  # type: ignore[call-arg]


def _build_run_owner_key(run_id: str) -> str:
    """Build the Redis key that holds the user id of a run's owner.

    Args:
        run_id: The run's id.

    Returns:
        The key, e.g. 'prod:run_owner:{run_id}'.
    """
    return f'{settings.app_env.value}:run_owner:{run_id}'


def write_run_owner(run_id: str, user_id: str) -> None:
    """Save which user started a run, for as long as its result is kept.

    Args:
        run_id: The run's id.
        user_id: The id of the user who started it.

    Returns:
        None.

    Raises:
        redis.RedisError: When Redis fails, so the run is not started
            without an owner.
    """
    get_client(settings.broker_redis_settings).set(
        _build_run_owner_key(run_id), user_id, ex=TTL_SECONDS
    )


def read_run_owner(run_id: str) -> str | None:
    """Read which user started a run.

    Args:
        run_id: The run's id.

    Returns:
        The user id, or None when no owner is saved for the run.

    Raises:
        redis.RedisError: When Redis fails.
    """
    saved_user_id = get_client(settings.broker_redis_settings).get(
        _build_run_owner_key(run_id)
    )
    # this Redis client returns saved text as bytes
    return saved_user_id.decode() if saved_user_id else None  # type: ignore
