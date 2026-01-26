dev:
	poetry run uvicorn horizon_mvp.api.main:app --reload --env-file .env

# Run FastAPI in Docker container
dev_docker:
	docker run -p 8000:8000 --env-file .env -e AWS_PROFILE=dev -e REDIS_BROKER_URL=redis://host.docker.internal:6379/0 -e REDIS_RESULT_BACKEND_URL=redis://host.docker.internal:6379/1 -e REDIS_CHECKPOINT_URL=redis://host.docker.internal:6380/0 -v ~/.aws:/home/fastapi/.aws:ro horizonapp-api:local

# Run FastAPI as if it were in staging (uses staging Redis, S3, account ID)
# Useful for testing ECS worker without changing local .env
dev_as_staging:
	@if [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	APP_ENV=staging \
	AWS_ACCOUNT_ID=158040762597 \
	REDIS_BROKER_URL=redis://default:eMvgsUaVjoPgS8fGugQ4JlVs69iwHsPJ@redis-18341.c15.us-east-1-4.ec2.cloud.redislabs.com:18341/0 \
	REDIS_RESULT_BACKEND_URL=redis://default:eMvgsUaVjoPgS8fGugQ4JlVs69iwHsPJ@redis-18341.c15.us-east-1-4.ec2.cloud.redislabs.com:18341/0 \
	REDIS_CHECKPOINT_URL=redis://default:eMvgsUaVjoPgS8fGugQ4JlVs69iwHsPJ@redis-18341.c15.us-east-1-4.ec2.cloud.redislabs.com:18341/0 \
	AWS_PROFILE=staging \
	poetry run uvicorn horizon_mvp.api.main:app --reload

dev_as_prod:
	@if [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	APP_ENV=prod \
	AWS_ACCOUNT_ID=840368272386 \
	REDIS_BROKER_URL=redis://default:sSlmtUvOIr8UKKbcLqABRVJ21n2pkVN2@redis-12528.c11.us-east-1-2.ec2.cloud.redislabs.com:12528/0 \
	REDIS_RESULT_BACKEND_URL=redis://default:sSlmtUvOIr8UKKbcLqABRVJ21n2pkVN2@redis-12528.c11.us-east-1-2.ec2.cloud.redislabs.com:12528/0 \
	REDIS_CHECKPOINT_URL=redis://default:sSlmtUvOIr8UKKbcLqABRVJ21n2pkVN2@redis-12528.c11.us-east-1-2.ec2.cloud.redislabs.com:12528/0 \
	AWS_PROFILE=prod \
	poetry run uvicorn horizon_mvp.api.main:app --reload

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
	PYTHONPATH=src poetry run celery -A horizon_mvp.worker.celery_app:app worker -l info --concurrency=1 || { \
		echo; \
		echo 'Celery exited. If you saw Redis errors, start Redis or set REDIS_* in .env (see .env.example).'; \
		exit 1; \
	}

# start celery worker without .env file (uses code defaults)
start_celery_worker_clean:
	@echo 'Starting without .env (using code defaults)'
	PYTHONPATH=src poetry run celery -A horizon_mvp.worker.celery_app:app worker -l info --concurrency=1

# ECS Worker Scaling Commands
scale_down_worker_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-worker-service --desired-count 0

scale_up_worker_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-worker-service --desired-count 1

scale_down_worker_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-worker-service --desired-count 0

scale_up_worker_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-worker-service --desired-count 1

# ECS API Scaling Commands
scale_down_api_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-api-service --desired-count 0

scale_up_api_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-api-service --desired-count 1

scale_down_api_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-api-service --desired-count 0

scale-up-api-prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-api-service --desired-count 1

# only show command output
check_api_task_count_staging:
	@aws ecs describe-services --profile staging --cluster horizonapp-staging --services horizonapp-staging-api-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'

# only show command output
check_api_task_count_prod:
	@aws ecs describe-services --profile prod --cluster horizonapp-prod --services horizonapp-prod-api-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'

# only show command output
check_worker_task_count_staging:
	@aws ecs describe-services --profile staging --cluster horizonapp-staging --services horizonapp-staging-worker-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'
# only show command output
check_worker_task_count_prod:
	@aws ecs describe-services --profile prod --cluster horizonapp-prod --services horizonapp-prod-worker-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'
