dev:
	poetry run uvicorn horizon_mvp.api.main:app --reload
# start the celery worker with the app instance in celery_app.py


# start celery worker and export all env variables from .env file
start_celery_worker:
	set -a && . .env && set +a && \
	exec poetry run celery -A horizon_mvp.app.celery_app:app worker -l info --concurrency=1
