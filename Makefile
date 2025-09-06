dev:
	poetry run uvicorn horizon_mvp.api.main:app --reload --env-file .env

# start the celery worker with the app instance in celery_app.py
# also make env variables available


# start celery worker and remind user to configure .env file
start_celery_worker:
	@if [ -f .env ]; then \
		echo 'Loading .env'; \
		set -a; . ./.env; set +a; \
	else \
		echo 'No .env found — using code defaults. To customize, copy .env.example -> .env'; \
	fi; \
	PYTHONPATH=src poetry run celery -A horizon_mvp.app.celery_app:app worker -l info --concurrency=1 || { \
		echo; \
		echo 'Celery exited. If you saw Redis errors, start Redis or set REDIS_* in .env (see .env.example).'; \
		exit 1; \
	}

# start celery worker without .env file
	.PHONY: start_celery_worker_clean
start_celery_worker_clean:
	@echo 'Starting without .env (using code defaults)'
	PYTHONPATH=src poetry run celery -A horizon_mvp.app.celery_app:app worker -l info --concurrency=1
