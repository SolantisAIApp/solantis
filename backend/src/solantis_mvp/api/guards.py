"""Route dependencies that admit a request and resolve who sent it.

FastAPI resolves dependencies only after routing, and only for routes
that declare them. Paths with no registered route, CORS preflights and
routes that ask for none never reach this module, which is what keeps
user ids from being minted for crawler and scanner traffic.
"""

import logging
import re
import time
import uuid

import redis
from fastapi import HTTPException, Request, Response

from solantis_mvp.api.config import settings
from solantis_mvp.api.helpers import rate_limit
from solantis_mvp.api.helpers.validation import valid_uuid
from solantis_mvp.config import Env
from solantis_mvp.redis import enqueue_locks

logger = logging.getLogger(__name__)

TEN_YEARS_SECONDS = 10 * 365 * 24 * 60 * 60

_TOO_FAST = 'Too many requests. Please wait a moment and try again.'
_DAILY_REACHED = 'Daily run limit reached. Please try again tomorrow.'
_CAPACITY_REACHED = (
    'Solantis is at capacity for today. Please try again tomorrow.'
)
_NOT_A_BROWSER = 'Forbidden'
_NO_IDENTITY = 'Could not identify the session for this request.'
_ALREADY_STARTING = (
    "I'm already starting a run for you. It will show in a moment."
)


def client_ip(request: Request) -> str:
    """
    Resolve the caller's IP address.

    The ALB appends the peer it saw to X-Forwarded-For, so the rightmost
    entry is the real client and any client-supplied prefix is not.

    Args:
        request: Incoming request.

    Returns:
        str: The client IP, or 'unknown' when there is no peer.
    """
    forwarded = request.headers.get('x-forwarded-for')
    if forwarded:
        return forwarded.split(',')[-1].strip()
    return request.client.host if request.client else 'unknown'


def require_browser_origin(request: Request) -> None:
    """
    Verify the request carries an Origin the frontend is served from.

    Browsers send Origin on every cross-site fetch the frontend makes;
    command line clients send none. No-op when limits are not enforced.

    Args:
        request: Incoming request.

    Returns:
        None. Raises HTTPException 403 when the origin is missing or
        not allowed.
    """
    if not settings.limits_enforced:
        return

    origin = request.headers.get('origin', '')
    if origin and origin in settings.cors_origins_list:
        return
    if (
        origin
        and settings.cors_origin_regex
        and re.fullmatch(settings.cors_origin_regex, origin)
    ):
        return

    logger.info(f'🤖 blocked origin={origin or "none"} ip={client_ip(request)}')
    raise HTTPException(status_code=403, detail=_NOT_A_BROWSER)


def require_ip_burst_limits(request: Request) -> None:
    """
    Reject a caller that sends requests faster than a human would.

    Counts the request against the per-second and per-minute limits of the
    caller's IP. No-op when limits are not enforced.

    Args:
        request: Incoming request.

    Returns:
        None. Raises HTTPException 429 when a limit is reached, or 503
        when the counter store is unreachable.
    """
    if not settings.limits_enforced:
        return

    ip_address = client_ip(request)
    # count this request in the IP's Redis counters for the current second
    # and minute, in one round trip, and reject it with 429 once the IP is
    # over either limit
    rate_limit.enforce(
        [
            rate_limit.LimitCheck(
                key=rate_limit.build_key('ip', ip_address, 'second'),
                limit=settings.ip_requests_per_second,
                message=_TOO_FAST,
                window_seconds=1,
            ),
            rate_limit.LimitCheck(
                key=rate_limit.build_key('ip', ip_address, 'minute'),
                limit=settings.ip_requests_per_minute,
                message=_TOO_FAST,
                window_seconds=rate_limit.SECONDS_PER_MINUTE,
            ),
        ]
    )


def _read_user_id(request: Request) -> str | None:
    """
    Read the user id the request already carries.

    Prefers the solantis_user cookie, then the device id the frontend
    forwards, which matches the id Amplitude uses.

    Args:
        request: Incoming request.

    Returns:
        str | None: The user id, or None when the request carries none.
    """
    cookie_id = valid_uuid(request.cookies.get('solantis_user'))
    if cookie_id:
        logger.info(f'👤 Existing user: {cookie_id}')
        return cookie_id

    device_id = valid_uuid(request.headers.get('x-solantis-device'))
    if device_id:
        logger.info(f'🔗 Adopted device id: {device_id}')
        return device_id

    return None


def _set_user_cookie(response: Response, user_id: str) -> None:
    """
    Persist a user id in the solantis_user cookie.

    Args:
        response: Response the cookie is attached to.
        user_id: Id to store.

    Returns:
        None.
    """
    # cross-site cookies (e.g. Vercel frontend → AWS-hosted API on
    # staging/prod) require SameSite=None + Secure to be sent on fetch
    # requests. Local dev is same-site over HTTP, so it stays on Lax.
    is_https_env = settings.app_env != Env.local
    response.set_cookie(
        key='solantis_user',
        value=user_id,
        max_age=TEN_YEARS_SECONDS,
        path='/',
        httponly=True,
        samesite='none' if is_https_env else 'lax',
        secure=is_https_env,
    )


def resolve_known_user(request: Request) -> str:
    """
    Resolve the user id of a caller that already started a run.

    Never mints an id, so feedback and gate replies are only accepted
    from a user id a run already used.

    Args:
        request: Incoming request.

    Returns:
        str: The user id carried by the request.

    Raises:
        HTTPException: 403 when the request carries no user id.
    """
    user_id = _read_user_id(request)
    if user_id is None:
        raise HTTPException(status_code=403, detail=_NO_IDENTITY)
    return user_id


def _take_enqueue_lock(user_id: str) -> None:
    """
    Take the user's lock for starting a run, or refuse a second run.

    Args:
        user_id: Id of the user starting the run.

    Returns:
        None. Raises HTTPException 409 when the API is already starting a
        run for the user, or 503 when Redis is unreachable.
    """
    try:
        acquired = enqueue_locks.acquire_enqueue_lock(user_id)
    except redis.RedisError:
        logger.warning('Enqueue lock store unavailable', exc_info=True)
        raise HTTPException(
            status_code=503, detail=rate_limit.UNAVAILABLE_MESSAGE
        )
    if not acquired:
        logger.info(f'🔒 second run refused user_id={user_id}')
        raise HTTPException(status_code=409, detail=_ALREADY_STARTING)


def release_enqueue_lock_quietly(user_id: str) -> None:
    """
    Free the user's lock after a request that started no run.

    A failure is only logged; the lock then expires on its own.

    Args:
        user_id: Id of the user whose request failed.

    Returns:
        None.
    """
    try:
        enqueue_locks.release_enqueue_lock(user_id)
    except redis.RedisError:
        logger.warning('Enqueue lock not released', exc_info=True)


def enqueue_guard(request: Request, response: Response) -> str:
    """
    Admit an enqueue request and resolve the caller's user id.

    Checks the origin, then refuses a second run of a user the API is
    already starting a run for, before the per-IP burst limits, so a
    double click gets that answer rather than "too many requests". Then
    resolves an identity, and checks the per-user burst limit and the
    daily caps. The user's lock stays held when the request is admitted,
    and is freed when a check refuses it. Saves its own time in
    milliseconds as `request.state.guard_ms`.

    Args:
        request: Incoming request.
        response: Response the solantis_user cookie is attached to.

    Returns:
        str: The user id to attribute the run to.

    Raises:
        HTTPException: 403 for a disallowed origin, 409 for a second run,
            429 when a limit is reached, 503 when Redis is unreachable.
    """
    start = time.perf_counter()
    require_browser_origin(request)

    # reading the id the request carries mints none, so the lock of a known
    # user is taken before the burst limits
    user_id = _read_user_id(request)
    if user_id is not None:
        _take_enqueue_lock(user_id)
    try:
        require_ip_burst_limits(request)

        # /tasks/enqueue is the only route that declares this dependency,
        # so it is the only path on which a new id can be minted
        if user_id is None:
            user_id = str(uuid.uuid4())
            logger.info(f'🆕 New user: {user_id}')
            _take_enqueue_lock(user_id)
        _set_user_cookie(response, user_id)

        if settings.limits_enforced:
            ip_address = client_ip(request)
            # the user's burst counter, then the daily counters, which only
            # move once a run is accepted, so these are read without
            # counting the request; all in one round trip
            rate_limit.enforce(
                [
                    rate_limit.LimitCheck(
                        key=rate_limit.build_key('user', user_id, 'minute'),
                        limit=settings.user_requests_per_minute,
                        message=_TOO_FAST,
                        window_seconds=rate_limit.SECONDS_PER_MINUTE,
                    ),
                    rate_limit.LimitCheck(
                        key=rate_limit.build_key('user', user_id, 'day'),
                        limit=settings.user_runs_per_day,
                        message=_DAILY_REACHED,
                    ),
                    rate_limit.LimitCheck(
                        key=rate_limit.build_key('ip', ip_address, 'day'),
                        limit=settings.ip_runs_per_day,
                        message=_DAILY_REACHED,
                    ),
                    rate_limit.LimitCheck(
                        key=rate_limit.build_key('global', 'day'),
                        limit=settings.global_runs_per_day,
                        message=_CAPACITY_REACHED,
                    ),
                ]
            )
    except HTTPException:
        # the lock is taken by now only when a user id was resolved
        if user_id is not None:
            release_enqueue_lock_quietly(user_id)
        raise

    request.state.guard_ms = round((time.perf_counter() - start) * 1000)
    return user_id


def record_run(request: Request, user_id: str) -> None:
    """
    Count one accepted run against the per-user, per-IP and global caps.

    Args:
        request: Incoming request, used for the caller's IP.
        user_id: Id the run is attributed to.

    Returns:
        None. Raises HTTPException 503 when the counter store is
        unreachable.
    """
    if not settings.limits_enforced:
        return

    rate_limit.count_daily(
        [
            (
                rate_limit.build_key('user', user_id, 'day'),
                settings.user_runs_per_day,
            ),
            (
                rate_limit.build_key('ip', client_ip(request), 'day'),
                settings.ip_runs_per_day,
            ),
            (
                rate_limit.build_key('global', 'day'),
                settings.global_runs_per_day,
            ),
        ]
    )
