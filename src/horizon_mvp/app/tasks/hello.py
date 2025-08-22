import time

from celery import shared_task


# register task
@shared_task(name='hello')
def hello() -> str:
    time.sleep(10)  # simulate real work
    return 'Hello, World!'  # task result stored in redis
