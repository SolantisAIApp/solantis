import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Literal

import redis
from celery.result import AsyncResult
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from kombu.exceptions import OperationalError  # type: ignore[import-untyped]
from pydantic import BaseModel, Field, ValidationError

from solantis_mvp.api.config import settings as app_settings
from solantis_mvp.api.constants import (
    MAX_SOURCE_FILES,
    MAX_SOURCE_SIZE_BYTES,
    MAX_TARGET_SIZE_BYTES,
)
from solantis_mvp.api.guards import (
    enqueue_guard,
    record_run,
    release_enqueue_lock_quietly,
    require_browser_origin,
    require_ip_burst_limits,
    resolve_known_user,
)
from solantis_mvp.api.helpers.ecs_scaler import (
    ensure_workers_running,
    scale_down_if_idle,
    write_input_page_opened_note,
)
from solantis_mvp.api.helpers.user_feedback import (
    GateReplyFeedback,
    append_user_feedback_quietly,
)
from solantis_mvp.api.helpers.validation import (
    reject_duplicate_sources,
    validate_uploaded_file,
)
from solantis_mvp.constants import (
    SOURCE_EXTENSIONS,
    TARGET_EXTENSIONS,
    TTL_SECONDS,
)
from solantis_mvp.helpers.confidence_filter import write_filtered_dataset
from solantis_mvp.helpers.file_storage import (
    StorageError,
    generate_presigned_get_url,
    s3,
    s3_uri_to_key,
    upload_raw_to_s3,
)
from solantis_mvp.redis import paused_runs, run_events, run_owners, task_runs
from solantis_mvp.schemas.gate_reply import GateReply
from solantis_mvp.schemas.graph_response import GraphResponse
from solantis_mvp.schemas.run_event import RunEvent
from solantis_mvp.worker.celery_app import app as celery_app

# groups endpoints under /tasks prefix
router = APIRouter(prefix='/tasks', tags=['tasks'])
logger = logging.getLogger(__name__)

# a generic error message to avoid leaking details
_FAILED_RUN = 'An error occurred while processing your request'

# messages for a gate reply the API rejects, one per failed check
_RUN_NOT_PAUSED = 'This run is not waiting for a reply.'
_USER_MISMATCH = 'This run was started by another user.'
_INTERRUPT_MISMATCH = 'This reply does not answer the question the run is on.'
_REDIS_UNAVAILABLE = 'Service temporarily unavailable. Please try again.'
_RESUME_NOT_QUEUED = 'The run could not be resumed. Please try again.'

_DOWNLOAD_NOT_PREPARED = 'The file could not be prepared. Please try again.'


# define response schema for enqueue endpoint
class EnqueueResponse(BaseModel):
    task_id: str


class ResultResponse(BaseModel):
    state: Literal[
        'PENDING', 'STARTED', 'RETRY', 'SUCCESS', 'FAILURE', 'REVOKED'
    ]
    result: GraphResponse | None = None
    error: str | None = None
    events: list[RunEvent] = []


class DownloadRequest(BaseModel):
    # the lowest confidence a filled value needs to stay in the file
    min_confidence: float = Field(ge=0, le=1)
    format: Literal['parquet', 'csv']


class DownloadResponse(BaseModel):
    download_url: str
    # the filled values left in the file; None for the finished file, which
    # holds every fill
    filled_count: int | None


def _measure_ms(since: float) -> tuple[int, float]:
    """Measure the milliseconds since a perf_counter reading.

    Args:
        since: The earlier time.perf_counter() reading.

    Returns:
        The elapsed milliseconds, rounded, and the new reading, from which
        the next part is measured.
    """
    now = time.perf_counter()
    elapsed_ms = round((now - since) * 1000)
    return elapsed_ms, now


def _wake_workers_quietly() -> None:
    """Start the ECS workers if they are idle, logging a failure.

    Returns:
        None.
    """
    try:
        # only scales up if running in prod, otherwise does nothing
        ensure_workers_running()
    except Exception:
        logger.warning('ECS scale-up failed', exc_info=True)


@router.post(
    '/enqueue', status_code=202
)  # 202: request is valid, async work will be done
def enqueue_task(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    target_file: UploadFile = File(...),
    source_files: list[UploadFile] = File(default=[]),
    # runs before this handler: rejects non-browser and rate-limited
    # callers and a second run, then returns the user id to attribute the
    # run to, with the user's enqueue lock held
    user_id: str = Depends(enqueue_guard),
) -> EnqueueResponse:
    """
    Receives uploaded files from the user (multipart/form-data),
    validates them, uploads them to S3, and enqueues the Celery run.

    Logs the milliseconds of each part of the request in one line. The
    user's enqueue lock is freed when the run is not queued, so the user
    can send the files again at once.
    """
    handler_start = time.perf_counter()
    clock = handler_start
    # the milliseconds of each part, in the order they run
    part_ms = {'guard': request.state.guard_ms}

    # generate a unique run id before sending the task for tracability
    run_id = str(uuid.uuid4())

    # define a timestamp to use for unique filenames
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')

    try:
        if len(source_files) > MAX_SOURCE_FILES:
            raise HTTPException(
                status_code=400,  # bad request
                detail=(
                    f'Too many source files. Please upload at most '
                    f'{MAX_SOURCE_FILES}.'
                ),
            )

        # validate uploaded target file
        validate_uploaded_file(
            upload_file=target_file,
            allowed_exts=TARGET_EXTENSIONS,
            max_size=MAX_TARGET_SIZE_BYTES,
        )
        # validate uploaded source files
        for source_file in source_files:
            validate_uploaded_file(
                upload_file=source_file,
                allowed_exts=SOURCE_EXTENSIONS,
                max_size=MAX_SOURCE_SIZE_BYTES,
            )
        # the checks above look at each file alone; this one compares the
        # sources with each other: no two may share a name or their data
        reject_duplicate_sources(source_files)
        part_ms['validate'], clock = _measure_ms(clock)

        # upload the target and source files to S3 at the same time, one
        # thread each
        with ThreadPoolExecutor(max_workers=1 + len(source_files)) as pool:
            target_upload = pool.submit(
                upload_raw_to_s3,
                upload_file=target_file,
                bucket=app_settings.aws_data_bucket,
                kind='target',
                run_id=run_id,
                timestamp=timestamp,
                user_id=user_id,
            )
            source_uploads = [
                pool.submit(
                    upload_raw_to_s3,
                    upload_file=source_file,
                    bucket=app_settings.aws_data_bucket,
                    kind='source',
                    run_id=run_id,
                    timestamp=timestamp,
                    user_id=user_id,
                )
                for source_file in source_files
            ]
        try:
            target_uri = target_upload.result()
        except StorageError:
            raise HTTPException(
                # service unavailable
                status_code=503,
                detail='Failed to upload target file to storage',
            )
        try:
            source_uris = [upload.result() for upload in source_uploads]
        except StorageError:
            raise HTTPException(
                # service unavailable
                status_code=503,
                detail='Failed to upload source file(s) to storage',
            )
        part_ms['s3'], clock = _measure_ms(clock)

        # save who started the run before it is queued, so only they can
        # poll its events and result; without an owner the run is not
        # started
        try:
            run_owners.write_run_owner(run_id, user_id)
        # a wrong Redis password or config is our error and fails every
        # request until fixed; caught first since it subclasses
        # ConnectionError
        except redis.AuthenticationError as error:
            logger.error(
                '🚨 run owner not saved run_id=%s error=%r', run_id, error
            )
            raise HTTPException(status_code=500, detail='Internal server error')
        # Redis unreachable, too slow, full or read-only: temporary, so the
        # user can submit again
        except redis.RedisError as error:
            logger.warning(
                '⚠️ run owner not saved run_id=%s error=%r', run_id, error
            )
            raise HTTPException(status_code=503, detail=_REDIS_UNAVAILABLE)
        part_ms['owner'], clock = _measure_ms(clock)

        try:
            queued_task = celery_app.send_task(
                'run_fill_graph',
                # build the input state to pass to the graph
                kwargs={
                    'input_state': {
                        'user_id': user_id,  # from solantis_user cookie
                        'target_uri': target_uri,  # target file URI
                        'source_uris': source_uris,  # source file URIs
                    }
                },
                task_id=run_id,  # use run_id as task_id for tracability
            )
        # Redis down, tell caller to try again, temporarily unavailable
        except OperationalError:
            raise HTTPException(status_code=503, detail='Broker unavailable')
        # for everything else, raise 500
        except Exception:
            raise HTTPException(status_code=500, detail='Internal server error')
        part_ms['queue'], clock = _measure_ms(clock)
    # the run is not queued, so the user may send the files again at once
    except Exception:
        release_enqueue_lock_quietly(user_id)
        raise

    # count the queued run against the per-user, per-IP and global daily
    # caps; the lock stays until it expires, so a click while the page
    # changes to planning starts no second run
    record_run(request=request, user_id=user_id)
    part_ms['record'], clock = _measure_ms(clock)

    # scale up the ECS workers if at 0, after the response is sent; opening
    # the upload page already wakes them, so this only covers workers that
    # stopped while the page was open
    background_tasks.add_task(_wake_workers_quietly)

    # before returning, add no-cache headers to avoid caching task id
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'

    handler_ms, _ = _measure_ms(handler_start)
    parts_text = ' '.join(f'{part}={ms}' for part, ms in part_ms.items())
    logger.info(
        f'⏱️ [enqueue] {parts_text} total={part_ms["guard"] + handler_ms} ms'
    )
    return EnqueueResponse(task_id=queued_task.task_id)


@router.post(
    '/respond',
    status_code=202,
    # run before this handler and reject non-browser and too fast callers
    dependencies=[
        Depends(require_browser_origin),
        Depends(require_ip_burst_limits),
    ],
)
def respond_to_gate(
    reply: GateReply,
    background_tasks: BackgroundTasks,
    # the caller's user id from the cookie or device header, never a new one
    user_id: str = Depends(resolve_known_user),
) -> EnqueueResponse:
    """
    Resume a paused run with the user's reply to its gate.

    Checks the reply against the run's paused-run marker, claims the
    marker so only one reply resumes the run, then enqueues the resume.
    After the response, it saves the reply in the user's feedback file.

    Args:
        reply: The user's answer, e.g. GateReply(run_id='{run_id}',
            interrupt_id='{run_id}:plan_approval:1',
            values={'decision': 'approve'}).
        background_tasks: The work FastAPI runs after the response.
        user_id: The caller's user id.

    Returns:
        EnqueueResponse: The resume task's id, which the frontend polls
        next, e.g. EnqueueResponse(task_id='{task_id}').

    Raises:
        HTTPException: 403 when the run belongs to another user, 409 when
            the run is not waiting for this reply, 503 when Redis or the
            broker is unreachable, 500 for anything else.
    """
    broker_redis = app_settings.broker_redis_settings
    # the Redis key of the run's paused-run marker, e.g.
    # 'prod:paused_run:{run_id}'
    key = paused_runs.build_key(app_settings.app_env.value, reply.run_id)

    try:
        paused_run_marker = paused_runs.read(broker_redis, key)
        # no marker means the run already got its reply, ended, expired or
        # never existed, so there is nothing to resume
        if paused_run_marker is None:
            logger.info(
                f'⚠️ reply rejected run_id={reply.run_id} reason=run_not_paused'
            )
            raise HTTPException(status_code=409, detail=_RUN_NOT_PAUSED)
        if paused_run_marker['user_id'] != user_id:
            logger.info(
                f'⚠️ reply rejected run_id={reply.run_id} reason=user_mismatch'
            )
            raise HTTPException(status_code=403, detail=_USER_MISMATCH)
        if paused_run_marker['interrupt_id'] != reply.interrupt_id:
            logger.info(
                f'⚠️ reply rejected run_id={reply.run_id} '
                'reason=interrupt_mismatch'
            )
            raise HTTPException(status_code=409, detail=_INTERRUPT_MISMATCH)
        # claim runs Redis DEL on the marker and returns True only if DEL
        # deleted it, so of two replies sent at the same time only the
        # first gets True
        claimed_by_this_reply = paused_runs.claim(broker_redis, key)
        if not claimed_by_this_reply:
            logger.info(
                f'⚠️ reply rejected run_id={reply.run_id} reason=already_claimed'
            )
            raise HTTPException(status_code=409, detail=_RUN_NOT_PAUSED)
    # the checks can't run without Redis, so tell the caller to try again
    except redis.RedisError:
        logger.warning(
            f'⚠️ paused-run marker unreadable run_id={reply.run_id}',
            exc_info=True,
        )
        raise HTTPException(status_code=503, detail=_REDIS_UNAVAILABLE)

    # scale up ECS workers if at 0, since they may have scaled down while
    # the user reviewed; non-blocking, the task is queued in Redis anyway
    try:
        ensure_workers_running()
    except Exception:
        logger.warning('ECS scale-up failed', exc_info=True)

    try:
        # queue the resume task with the whole reply; a graph worker picks
        # it up and continues the run
        async_result = celery_app.send_task(
            'resume_graph_run',
            kwargs={'reply': reply.model_dump()},
        )
    # the resume message never reached the queue, e.g. Redis was
    # unreachable, refused Celery a connection or was full; the run is still
    # paused, so put the marker back and the user can send the reply again
    except Exception as send_err:
        try:
            paused_runs.write(
                broker_redis, key, user_id, reply.interrupt_id, TTL_SECONDS
            )
        # Redis is down for this client too, so the run stays unresumable
        # until its saved state expires
        except redis.RedisError:
            logger.error(
                f'❌ paused-run marker not restored run_id={reply.run_id}',
                exc_info=True,
            )
        # Redis down, tell caller to try again, temporarily unavailable
        if isinstance(send_err, OperationalError):
            raise HTTPException(status_code=503, detail=_REDIS_UNAVAILABLE)
        raise HTTPException(status_code=500, detail=_RESUME_NOT_QUEUED)

    logger.info(
        f'✅ resume queued run_id={reply.run_id} '
        f'interrupt_id={reply.interrupt_id} task_id={async_result.id}'
    )
    # the page polls this new task from now on, so link it to the run
    # whose events it needs
    task_runs.write_task_run(async_result.id, reply.run_id)
    # the user's decision is feedback on the run; written after the
    # response, so the click never waits for S3 and a failure never reaches
    # the user
    background_tasks.add_task(
        append_user_feedback_quietly,
        user_id,
        GateReplyFeedback(
            run_id=reply.run_id,
            task_id=async_result.id,
            interrupt_id=reply.interrupt_id,
            values=reply.values,
        ),
    )
    return EnqueueResponse(task_id=async_result.id)


def _require_run_owner(run_id: str, user_id: str) -> None:
    """Let only the user who started a run read its events and result.

    Args:
        run_id: The run's id.
        user_id: The caller's user id, from the solantis_user cookie.

    Returns:
        None.

    Raises:
        HTTPException: 403 when the run has no saved owner or another user
            started it, 503 when Redis fails.
    """
    try:
        owner_id = run_owners.read_run_owner(run_id)
    except redis.RedisError as error:
        logger.warning('⚠️ run owner not read run_id=%s error=%r', run_id, error)
        raise HTTPException(status_code=503, detail=_REDIS_UNAVAILABLE)
    if owner_id != user_id:
        raise HTTPException(status_code=403, detail=_USER_MISMATCH)


@router.get('/result/{task_id}', status_code=200)
def get_result(
    task_id: str,
    start_index: int = Query(default=0, ge=0),
    user_id: str = Depends(resolve_known_user),
) -> ResultResponse:
    """Poll the Celery result backend for the given task id and return its
    state and result if available, along with the run's events from
    start_index on, the number of events the caller already has. Only the
    user who started the run gets an answer."""
    # a resume task has a link to its run, a run's first task has none
    # because its task id is the run id
    run_id = task_runs.read_run_id_of_task(task_id) or task_id
    _require_run_owner(run_id, user_id)
    try:
        res = AsyncResult(task_id, app=celery_app)
        events = run_events.read_run_events(run_id, start_index)

        if res.state == 'SUCCESS':
            try:
                graph_response = GraphResponse.model_validate(res.result)
            except ValidationError as err:
                # a result the frontend can't render is a failed run
                logger.error(f'Task {task_id} result is invalid: {err}')
                return ResultResponse(
                    state='FAILURE', error=_FAILED_RUN, events=events
                )
            return ResultResponse(
                state='SUCCESS', result=graph_response, events=events
            )

        if res.state == 'FAILURE':
            # log the Celery error with full traceback for debugging
            logger.error(f'Task {task_id} failed: {res.info}\n{res.traceback}')
            return ResultResponse(
                state='FAILURE', error=_FAILED_RUN, events=events
            )

        if res.state == 'PENDING':
            return ResultResponse(state='PENDING', events=events)

        if res.state == 'STARTED':
            return ResultResponse(state='STARTED', events=events)

        if res.state == 'REVOKED':
            logger.info(f'Task {task_id} was cancelled')
            return ResultResponse(
                state='REVOKED', error='Task was cancelled by user'
            )

        return ResultResponse(state=res.state, events=events)
    except OperationalError:
        # Redis result backend error, tell caller to try again
        raise HTTPException(
            status_code=503, detail='result backend unavailable'
        )
    except Exception:
        # for everything else, raise 500
        raise HTTPException(status_code=500, detail='internal error')


@router.post(
    '/{run_id}/download',
    status_code=200,
    # run before this handler and reject non-browser and too fast callers
    dependencies=[
        Depends(require_browser_origin),
        Depends(require_ip_burst_limits),
    ],
)
def prepare_download(
    run_id: str,
    body: DownloadRequest,
    user_id: str = Depends(resolve_known_user),
) -> DownloadResponse:
    """Make a new link to the filled dataset, filtered by confidence.

    A confidence of 0 keeps every fill, so the link is to the run's
    finished file. Above 0, a file without the fills below it is stored
    next to the finished one. Another such request in the same format
    overwrites it.

    Args:
        run_id: The run whose result the user downloads.
        body: The lowest confidence a filled value needs to stay, and the
            file format.
        user_id: The caller's user id.

    Returns:
        A link to the file, to be used right away because it stops working
        when the API's AWS login expires, and how many filled values a
        filtered file holds.

    Raises:
        HTTPException: 403 when another user started the run, 503 when
            the file could not be prepared or Redis fails.
    """
    _require_run_owner(run_id, user_id)
    run_uri = f's3://{app_settings.aws_data_bucket}/{user_id}/{run_id}'
    filled_count = None
    try:
        if body.min_confidence == 0:
            file_uri = f'{run_uri}/outputs/result_dataset.{body.format}'
            # raises when the file is missing, since a link to it would
            # only fail in the browser
            s3.head_object(
                Bucket=app_settings.aws_data_bucket,
                Key=s3_uri_to_key(file_uri),
            )
        else:
            file_uri = f'{run_uri}/outputs/filtered_dataset.{body.format}'
            filled_count = write_filtered_dataset(
                scored_uri=f'{run_uri}/intermediary/scored_target.parquet',
                result_uri=f'{run_uri}/outputs/result_dataset.parquet',
                filtered_uri=file_uri,
                min_confidence=body.min_confidence,
                file_format=body.format,
            )
        download_url = generate_presigned_get_url(file_uri, TTL_SECONDS)
    except Exception as error:
        # only the kind of error, since its message can hold dataset values
        logger.error(
            f'❌ download failed run_id={run_id} format={body.format} '
            f'min_confidence={body.min_confidence} '
            f'error={type(error).__name__}'
        )
        raise HTTPException(status_code=503, detail=_DOWNLOAD_NOT_PREPARED)

    logger.info(
        f'✅ download ready run_id={run_id} format={body.format} '
        f'min_confidence={body.min_confidence} filled_count={filled_count}'
    )
    return DownloadResponse(
        download_url=download_url, filled_count=filled_count
    )


@router.post(
    '/wake-workers',
    status_code=202,
    # run before this handler and reject non-browser and too fast callers
    dependencies=[
        Depends(require_browser_origin),
        Depends(require_ip_burst_limits),
    ],
)
def wake_workers() -> None:
    """Record an input page visit and start the workers if they are idle.

    Workers take about a minute to start, about what a user takes to pick
    their files. A failure is only logged, since submitting a run starts
    the workers too if they are idle.

    Returns:
        None.
    """
    try:
        # record the visit in Redis, so a scale-down check in the next few
        # minutes leaves the workers running while the user picks files
        write_input_page_opened_note()
        # start the workers if they are idle at 0, otherwise this does
        # nothing; also does nothing outside production
        ensure_workers_running()
    except Exception:
        logger.warning('Waking the workers failed', exc_info=True)


@router.post('/scale-down', status_code=200)
def scale_down_workers() -> dict[str, str]:
    """Scale both worker ECS services to 0 if idle. Prod only.

    Triggered by CloudWatch EventBridge every 15 minutes in production.
    Checks Redis queue depth and active workers before scaling down.
    Returns immediately with no action in non-prod environments.
    """
    try:
        # scales down if no tasks are in the queue and no workers are running
        # for both graph and notebook services
        return scale_down_if_idle()
    except Exception:
        logger.error('Scale-down check failed', exc_info=True)
        raise HTTPException(status_code=500, detail='Scale-down check failed')
