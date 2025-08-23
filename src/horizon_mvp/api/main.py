from celery.result import AsyncResult
from fastapi import FastAPI

from horizon_mvp.app.celery_app import app as celery_app

app = FastAPI()


@app.get('/ping')
def ping() -> dict[str, bool]:
    return {'ok': True}


@app.post('/')
def queue_hello() -> dict[str, str]:
    res = celery_app.send_task('hello')  # enqueue task to Redis broker
    return {'task_id': res.task_id}  # returns a task id


@app.get('/result/{task_id}')
def get_result(task_id: str) -> dict[str, object]:
    # get result status and result from result backend
    res = AsyncResult(task_id, app=celery_app)

    if res.state == 'SUCCESS':
        return {'state': 'SUCCESS', 'result': res.result}

    if res.state == 'FAILURE':
        return {
            'state': 'FAILURE',
            'error': str(res.info),
        }  # return excpetion on failure

    return {'state': res.state}
