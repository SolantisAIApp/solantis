dev:
	poetry run uvicorn horizon_mvp.api.main:app --reload
start_celery_worker:
	poetry run celery -A horizon_mvp.app.celery_app.app worker -l info --concurrency=1
