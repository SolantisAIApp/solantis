import logging
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from celery.result import AsyncResult
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from kombu.exceptions import OperationalError  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from solantis_mvp.api.config import settings as app_settings
from solantis_mvp.api.constants import (
    MAX_SOURCE_FILES,
    MAX_SOURCE_SIZE_BYTES,
    MAX_TARGET_SIZE_BYTES,
)
from solantis_mvp.api.guards import enqueue_guard, record_run
from solantis_mvp.api.helpers.ecs_scaler import (
    ensure_workers_running,
    scale_down_if_idle,
)
from solantis_mvp.api.helpers.validation import validate_uploaded_file
from solantis_mvp.config import SOURCE_EXTENSIONS, TARGET_EXTENSIONS
from solantis_mvp.helpers.file_storage import StorageError, upload_raw_to_s3
from solantis_mvp.worker.celery_app import app as celery_app

# groups endpoints under /tasks prefix
router = APIRouter(prefix='/tasks', tags=['tasks'])
logger = logging.getLogger(__name__)


# define response schema for enqueue endpoint
class EnqueueResponse(BaseModel):
    task_id: str


class ResultResponse(BaseModel):
    state: Literal[
        'PENDING', 'STARTED', 'RETRY', 'SUCCESS', 'FAILURE', 'REVOKED'
    ]
    # TODO: make result type stricter once dev is complete
    # currently Any to allow intermediary results during development
    result: Any | None = None
    error: str | None = None


class CancelResponse(BaseModel):
    task_id: str
    message: str


# request body for /tasks/approve-sample
class FullDatasetApprovalRequest(BaseModel):
    # fail fast on typo'd field names rather than ignoring them
    model_config = ConfigDict(extra='forbid')
    # task id of the sample run being approved
    task_id: str
    # optional user-set floor; ge/le bounds yield 422 on out-of-range
    confidence_threshold: Optional[float] = Field(None, ge=0, le=1)


@router.post(
    '/enqueue', status_code=202
)  # 202: request is valid, async work will be done
def enqueue_task(
    request: Request,
    response: Response,
    target_file: UploadFile = File(...),
    source_files: list[UploadFile] = File(default=[]),
    # runs before this handler: rejects non-browser and rate-limited
    # callers, then returns the user id to attribute the run to
    user_id: str = Depends(enqueue_guard),
) -> EnqueueResponse:
    """
    Receives uploaded files from the user (multipart/form-data),
    validates them, uploads them to S3, and enqueues the Celery run.
    """
    # generate a unique run id before sending the task for tracability
    run_id = str(uuid.uuid4())

    # define a timestamp to use for unique filenames
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')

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

    try:
        # upload target file to S3
        target_uri = upload_raw_to_s3(
            upload_file=target_file,
            bucket=app_settings.aws_data_bucket,
            kind='target',
            run_id=run_id,
            timestamp=timestamp,
            user_id=user_id,
        )
    except StorageError:
        raise HTTPException(
            # service unavailable
            status_code=503,
            detail='Failed to upload target file to storage',
        )

    try:
        # upload source files to S3
        source_uris = [
            upload_raw_to_s3(
                upload_file=src,
                bucket=app_settings.aws_data_bucket,
                kind='source',
                run_id=run_id,
                timestamp=timestamp,
                user_id=user_id,
            )
            for src in source_files
        ]
    except StorageError:
        raise HTTPException(
            # service unavailable
            status_code=503,
            detail='Failed to upload source file(s) to storage',
        )

    # scale up ECS workers if at 0 — non-blocking, task is queued
    # in Redis immediately regardless of whether workers are running
    try:
        # only scales up if running in prod, otherwise does nothing
        ensure_workers_running()
    except Exception:
        logger.warning('ECS scale-up failed', exc_info=True)

    try:
        r = celery_app.send_task(
            'run_true_impute_graph',
            # build the input state to pass to the graph
            kwargs={
                'input_state': {
                    'user_id': user_id,  # from solantis_user cookie
                    'target_uri': target_uri,  # target file URI
                    'source_uris': source_uris,  # list of source file URIs
                }
            },
            task_id=run_id,  # use run_id as task_id for tracability
        )

        # count the queued run against the per-user, per-IP and
        # global daily caps
        record_run(request=request, user_id=user_id)

        # before returning, add no-cache headers to avoid caching task id
        response.headers['Cache-Control'] = (
            'no-cache, no-store, must-revalidate'
        )
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'

        return EnqueueResponse(task_id=r.task_id)
    # Redis down, tell caller to try again, temporarily unavailable
    except OperationalError:
        raise HTTPException(status_code=503, detail='Broker unavailable')
    # for everything else, raise 500
    except Exception:
        raise HTTPException(status_code=500, detail='Internal server error')


@router.post('/approve-sample', status_code=202)
def approve_sample(
    response: Response,
    body: FullDatasetApprovalRequest,
) -> EnqueueResponse:
    """Approve a completed sample run and enqueue the full-dataset run.

    Args:
        body: sample task_id and optional confidence_threshold.

    Returns:
        EnqueueResponse with the new full-dataset task_id, pollable
        via GET /tasks/result/{task_id}.

    Raises:
        404 if the sample task_id is unknown or its result has expired.
        400 if the sample run failed or is not yet complete.
        422 if confidence_threshold is outside [0, 1] or unknown fields
            are present in the body.
        503 if the result backend or broker is unreachable.
    """
    # check sample run state before enqueueing
    try:
        sample_state = AsyncResult(body.task_id, app=celery_app).state
    except OperationalError:
        raise HTTPException(
            status_code=503,
            detail='Result backend unavailable. Please try again shortly.',
        )

    # PENDING means Celery has no record of the task — either the
    # task_id was never issued or the result has expired (24h TTL)
    if sample_state == 'PENDING':
        raise HTTPException(
            status_code=404,
            detail=(
                'Sample run not found or expired. Please re-run the '
                'sample analysis.'
            ),
        )
    if sample_state == 'FAILURE':
        raise HTTPException(
            status_code=400,
            detail=(
                'Sample run failed. Please re-run the sample analysis '
                'before approving.'
            ),
        )
    if sample_state != 'SUCCESS':
        # STARTED, RETRY, REVOKED, etc. — sample isn't ready
        raise HTTPException(
            status_code=400,
            detail=(
                f'Sample run is not complete (state: {sample_state}). '
                'Please wait for it to finish.'
            ),
        )

    # scale up ECS workers if at 0 — the user may have reviewed the
    # sample for >15 min, in which case the idle scale-down ticker
    # could have brought workers to zero
    try:
        # only scales up if running in prod, otherwise does nothing
        ensure_workers_running()
    except Exception:
        logger.warning('ECS scale-up failed', exc_info=True)

    try:
        # let Celery mint a fresh task_id for the full run; the
        # logical run_id is reused inside the task from the sample's
        # SampleRunResult.run_id
        async_result = celery_app.send_task(
            'run_full_dataset_imputation',
            kwargs={
                'task_id': body.task_id,
                'confidence_threshold': body.confidence_threshold,
            },
        )
        # prevent intermediaries from caching a response carrying a
        # fresh task_id
        response.headers['Cache-Control'] = (
            'no-cache, no-store, must-revalidate'
        )
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'

        return EnqueueResponse(task_id=async_result.task_id)
    except OperationalError:
        raise HTTPException(status_code=503, detail='Broker unavailable')
    except Exception:
        raise HTTPException(status_code=500, detail='Internal server error')


@router.get('/result/{task_id}', status_code=200)
def get_result(task_id: str) -> ResultResponse:
    """Poll the Celery result backend for the given task id and return its state
    and result if available."""
    try:
        res = AsyncResult(task_id, app=celery_app)

        if res.state == 'SUCCESS':
            return ResultResponse(state='SUCCESS', result=res.result)

        if res.state == 'FAILURE':
            # log the Celery error with full traceback for debugging
            logger.error(f'Task {task_id} failed: {res.info}\n{res.traceback}')
            return ResultResponse(
                state='FAILURE',
                # return a generic error message to avoid leaking details
                error='An error occurred while processing your request',
            )

        if res.state == 'PENDING':
            return ResultResponse(state='PENDING')

        if res.state == 'STARTED':
            return ResultResponse(state='STARTED')

        if res.state == 'REVOKED':
            logger.info(f'Task {task_id} was cancelled')
            return ResultResponse(
                state='REVOKED', error='Task was cancelled by user'
            )

        return ResultResponse(state=res.state)
    except OperationalError:
        # Redis result backend error, tell caller to try again
        raise HTTPException(
            status_code=503, detail='result backend unavailable'
        )
    except Exception:
        # for everything else, raise 500
        raise HTTPException(status_code=500, detail='internal error')


@router.post('/cancel/{task_id}', status_code=202)
def cancel_task(task_id: str) -> CancelResponse:
    """
    Cancel a running Celery task by revoking it with termination.

    This sends a SIGTERM signal to the worker process executing the task.
    If the task has already completed or failed, this will have no effect.

    Args:
        task_id: The Celery task ID to cancel

    Returns:
        CancelResponse with cancellation status
    """
    try:
        # Get the task result to check current state
        res = AsyncResult(task_id, app=celery_app)

        # If task is already in terminal state, return early
        if res.state in ('SUCCESS', 'FAILURE'):
            return CancelResponse(
                task_id=task_id,
                message=f'Task already completed with state: {res.state}',
            )

        # Revoke the task with termination
        # terminate=True sends SIGTERM to worker
        # signal='SIGTERM' is the graceful shutdown signal
        celery_app.control.revoke(task_id, terminate=True, signal='SIGTERM')

        logger.info(f'Task {task_id} cancellation requested')

        return CancelResponse(
            task_id=task_id, message='Task cancellation requested'
        )

    except OperationalError:
        # Redis/broker unavailable
        raise HTTPException(
            status_code=503, detail='Broker unavailable, cannot cancel task'
        )
    except Exception as e:
        logger.error(f'Error cancelling task {task_id}: {str(e)}')
        raise HTTPException(status_code=500, detail='Failed to cancel task')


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
