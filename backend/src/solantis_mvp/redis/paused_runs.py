"""Paused-run markers: the worker marks a run paused at a gate, the API reads
it to validate the user's reply belongs to a paused run."""

import json
from typing import Any, Optional

from solantis_mvp.redis.client import get_client
from solantis_mvp.redis.config import RedisSettings


def build_key(app_env: str, run_id: str) -> str:
    """
    Build the key a run's paused-run marker is saved under.

    Args:
        app_env: The environment, e.g. 'local'.
        run_id: The paused run's id.

    Returns:
        str: The key, e.g. 'local:paused_run:{run_id}'.
    """
    return f'{app_env}:paused_run:{run_id}'


def write(
    settings: RedisSettings,
    key: str,
    user_id: str,
    interrupt_id: str,
    ttl_seconds: int,
) -> None:
    """
    Mark a run as paused at a gate.

    Args:
        settings: Redis connection settings.
        key: Paused-run marker key, from build_key().
        user_id: The user the run belongs to.
        interrupt_id: The id of the gate the run waits at, e.g.
            '{run_id}:plan_approval:1'.
        ttl_seconds: Lifetime of the paused-run marker in seconds.

    Returns:
        None. Raises redis.RedisError when Redis is unreachable.
    """
    paused_run_marker = {'user_id': user_id, 'interrupt_id': interrupt_id}
    get_client(settings).set(key, json.dumps(paused_run_marker), ex=ttl_seconds)


def read(settings: RedisSettings, key: str) -> Optional[dict[str, Any]]:
    """
    Read a run's paused-run marker.

    Args:
        settings: Redis connection settings.
        key: Paused-run marker key, from build_key().

    Returns:
        dict | None: The paused-run marker, e.g. {'user_id': '{user_id}',
        'interrupt_id': '{run_id}:plan_approval:1'}, or None when the run
        is not paused, a reply already claimed it, or it expired.
    """
    saved_json = get_client(settings).get(key)
    if saved_json is None:
        return None
    return json.loads(saved_json)  # type: ignore[arg-type]


def claim(settings: RedisSettings, key: str) -> bool:
    """
    Claim a run's paused-run marker for one reply by deleting it.

    Redis runs one command at a time, so of two replies sent at once only
    one deletes the key.

    Args:
        settings: Redis connection settings.
        key: Paused-run marker key, from build_key().

    Returns:
        bool: True when this call deleted the paused-run marker, False when
        it was already gone.
    """
    return get_client(settings).delete(key) == 1


def delete(settings: RedisSettings, key: str) -> None:
    """
    Delete a run's paused-run marker, whether or not it exists.

    Args:
        settings: Redis connection settings.
        key: Paused-run marker key, from build_key().

    Returns:
        None.
    """
    get_client(settings).delete(key)
