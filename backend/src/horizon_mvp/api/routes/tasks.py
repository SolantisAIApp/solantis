import json
import logging
import uuid
from datetime import datetime
from typing import Any, Literal

from celery.result import AsyncResult
from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from kombu.exceptions import OperationalError  # type: ignore[import-untyped]
from pydantic import BaseModel

from horizon_mvp.api.constants import (
    MAX_TARGET_SIZE_BYTES,
    SOURCE_EXTENSIONS,
    TARGET_EXTENSIONS,
)
from horizon_mvp.api.helpers.validation import validate_uploaded_file
from horizon_mvp.config import settings as app_settings
from horizon_mvp.helpers.file_storage import StorageError, upload_raw_to_s3
from horizon_mvp.worker.celery_app import app as celery_app

# groups endpoints under /tasks prefix
router = APIRouter(prefix='/tasks', tags=['tasks'])
logger = logging.getLogger(__name__)


# define response schema for enqueue endpoint
class EnqueueResponse(BaseModel):
    task_id: str


class ResultResponse(BaseModel):
    state: Literal['PENDING', 'STARTED', 'RETRY', 'SUCCESS', 'FAILURE']
    # TODO: make result type stricter once dev is complete
    # currently Any to allow intermediary results during development
    result: Any | None = None
    error: str | None = None


@router.post(
    '/enqueue', status_code=202
)  # 202: request is valid, async work will be done
def enqueue_task(
    response: Response,
    target_file: UploadFile = File(...),
    source_files: list[UploadFile] = File(...),
) -> EnqueueResponse:
    """
    Receives uploaded files from the user (multipart/form-data),
    validates them, uploads them to S3, and enqueues the Celery run.
    """

    # generate a unique run id before sending the task for tracability
    run_id = str(uuid.uuid4())

    # define a timestamp to use for unique filenames
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')

    # validate uploaded target file
    validate_uploaded_file(
        upload_file=target_file,
        allowed_exts=TARGET_EXTENSIONS,
        max_size=MAX_TARGET_SIZE_BYTES,
    )
    # validate uploaded source files, for now there's no size limit
    for source_file in source_files:
        validate_uploaded_file(
            upload_file=source_file,
            allowed_exts=SOURCE_EXTENSIONS,
            max_size=None,
        )

    try:
        # upload target file to S3
        target_uri = upload_raw_to_s3(
            upload_file=target_file,
            bucket=app_settings.aws_data_bucket,
            kind='target',
            run_id=run_id,
            timestamp=timestamp,
            user_id='420',  # mock, later this needs to be the actual user id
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
                user_id='420',  # mock, later the actual user id
            )
            for src in source_files
        ]
    except StorageError:
        raise HTTPException(
            # service unavailable
            status_code=503,
            detail='Failed to upload source file(s) to storage',
        )

    try:
        r = celery_app.send_task(
            'run_true_impute_graph',
            # build the input state to pass to the graph
            kwargs={
                'input_state': {
                    'target_uri': target_uri,  # target file URI
                    'source_uris': source_uris,  # list of source file URIs
                }
            },
            task_id=run_id,  # use run_id as task_id for tracability
        )
        # before returning, add no-cache headers to avoid caching task id
        response.headers['Cache-Control'] = (
            'no-cache, no-store, must-revalidate'
        )
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'

        return EnqueueResponse(task_id=r.task_id)
    # Redis down, tell caller to try again, temporarily unavailable
    except OperationalError:
        raise HTTPException(status_code=503, detail='broker unavailable')
    # for everything else, raise 500
    except Exception:
        raise HTTPException(status_code=500, detail='internal error')


@router.get('/result/{task_id}', status_code=200)
def get_result(task_id: str) -> ResultResponse:
    """Poll the Celery result backend for the given task id and return its state
    and result if available."""
    try:
        res = AsyncResult(task_id, app=celery_app)

        if res.state == 'SUCCESS':
            return ResultResponse(state='SUCCESS', result=res.result)

        if res.state == 'FAILURE':
            # parse structured error from exception if available
            error_message = 'Task failed'
            try:
                # res.info is the exception, try to parse JSON payload
                error_str = str(res.info)
                error_payload = json.loads(error_str)
                error_message = error_payload.get('message', error_message)
            except (json.JSONDecodeError, AttributeError, TypeError):
                # if parsing fails, use generic message
                pass

            logger.error(f'Task {task_id} failed: {res.state}: {res.info}')
            return ResultResponse(
                state='FAILURE',
                error=error_message,
            )

        if res.state == 'PENDING':
            return ResultResponse(state='PENDING')

        if res.state == 'STARTED':
            return ResultResponse(state='STARTED')

        return ResultResponse(state=res.state)
    except OperationalError:
        # Redis result backend error, tell caller to try again
        raise HTTPException(
            status_code=503, detail='result backend unavailable'
        )
    except Exception:
        # for everything else, raise 500
        raise HTTPException(status_code=500, detail='internal error')


# add a comment here, this should trigger backend CI but not Celery CI
