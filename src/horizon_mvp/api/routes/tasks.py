from typing import Annotated, Any, Literal

from celery.result import AsyncResult
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from horizon_mvp.app.celery_app import app as celery_app

# groups endpoints under /tasks prefix
router = APIRouter(prefix='/tasks', tags=['tasks'])


# define request schema for enqueue endpoint
class EnqueueRequest(BaseModel):
    source_uri: Annotated[
        str, StringConstraints(pattern=r'^gs://')
    ]  # must start with gs://


# define response schema for enqueue endpoint
class EnqueueResponse(BaseModel):
    task_id: str


class ResultResponse(BaseModel):
    state: Literal['PENDING', 'STARTED', 'RETRY', 'SUCCESS', 'FAILURE']
    result: Any | None = None
    error: str | None = None


@router.post('/enqueue', status_code=202)
def enqueue_task(payload: EnqueueRequest) -> EnqueueResponse:
    """Accepts a dataset source URI, enqueues a Celery task, and returns the
    task id."""
    source_uri = payload.source_uri
    if not isinstance(source_uri, str):
        raise HTTPException(status_code=400, detail='gcs uri required')

    r = celery_app.send_task(
        'run_true_impute_graph',
        kwargs={'input_state': {'source_uri': source_uri}},
    )
    return EnqueueResponse(task_id=r.task_id)


@router.get('/result/{task_id}', status_code=200)
def get_result(task_id: str) -> ResultResponse:
    """Poll the Celery result backend for the given task id and return its state
    and result if available."""
    res = AsyncResult(task_id, app=celery_app)

    if res.state == 'SUCCESS':
        return ResultResponse(state='SUCCESS', result=res.result)

    if res.state == 'FAILURE':
        return ResultResponse(
            state='FAILURE', error=str(res.info)
        )  # return excpetion on failure

    if res.state == 'PENDING':
        return ResultResponse(state='PENDING')

    if res.state == 'STARTED':
        return ResultResponse(state='STARTED')

    return ResultResponse(state=res.state)
