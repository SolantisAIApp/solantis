dev:
	poetry run uvicorn solantis_mvp.api.main:app --reload --env-file .env

# Run FastAPI in Docker container
dev_docker:
	docker run -p 8000:8000 --env-file .env -e AWS_PROFILE=dev -e REDIS_BROKER_URL=redis://host.docker.internal:6379/0 -e REDIS_RESULT_BACKEND_URL=redis://host.docker.internal:6379/1 -e REDIS_CHECKPOINT_URL=redis://host.docker.internal:6380/0 -v ~/.aws:/home/fastapi/.aws:ro horizonapp-api:local

# Run FastAPI as if it were in staging (uses staging Redis, S3, account ID)
# Useful for testing ECS worker without changing local .env
# Reads APP_ENV, AWS_ACCOUNT_ID, AWS_PROFILE, REDIS_BROKER_URL,
# REDIS_RESULT_BACKEND_URL and REDIS_CHECKPOINT_URL from .env.staging
# (git-ignored), after .env
dev_as_staging:
	@if [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	set -a; . ./.env.staging; set +a; \
	poetry run uvicorn solantis_mvp.api.main:app --reload

# Run FastAPI as if it were in prod (uses prod Redis, S3, account ID)
# Reads the same keys as dev_as_staging from .env.prod (git-ignored),
# after .env
dev_as_prod:
	@if [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	set -a; . ./.env.prod; set +a; \
	poetry run uvicorn solantis_mvp.api.main:app --reload

# start the celery worker with the app instance in celery_app.py
# also make env variables available


# start celery worker and remind user to configure .env file
# --pool=solo: avoids macOS multi-threaded fork crash when polars/AWS SDK
# read S3 from the dispatcher's merge pass (Security framework keychain
# access aborts in forked children).
start_celery_worker:
	@if [ -f .env ]; then \
		echo 'Loading .env'; \
		set -a; . ./.env; set +a; \
	else \
		echo 'No .env found — using code defaults. To customize, copy .env.example -> .env'; \
	fi; \
	PYTHONPATH=src poetry run celery -A solantis_mvp.worker.celery_app:app worker -Q celery -l info --pool=solo || { \
		echo; \
		echo 'Celery exited. If you saw Redis errors, start Redis or set REDIS_* in .env (see .env.example).'; \
		exit 1; \
	}

# start celery worker without .env file (uses code defaults)
start_celery_worker_clean:
	@echo 'Starting without .env (using code defaults)'
	PYTHONPATH=src poetry run celery -A solantis_mvp.worker.celery_app:app worker -Q celery -l info --pool=solo

# start sandbox worker (isolated heavy / LLM-driven compute on 'sandbox' queue:
# notebook execution + SQL queries).
# --pool=solo: avoids macOS multi-threaded fork crash when polars/AWS SDK
# read S3 (Security framework keychain access aborts in forked children).
start_sandbox_worker:
	@if [ -f .env ]; then \
		echo 'Loading .env'; \
		set -a; . ./.env; set +a; \
	fi; \
	PYTHONPATH=src poetry run celery -A solantis_mvp.worker.celery_app:app worker -Q sandbox -l info --pool=solo || { \
		echo; \
		echo 'Celery exited. If you saw Redis errors, start Redis or set REDIS_* in .env (see .env.example).'; \
		exit 1; \
	}

# ECS Worker Scaling Commands
scale_down_worker_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-worker-service --desired-count 0

scale_up_worker_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-worker-service --desired-count 1

scale_down_worker_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-worker-service --desired-count 0

scale_up_worker_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-worker-service --desired-count 1

# ECS Notebook Executor Scaling Commands
scale_down_notebook_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service solantisapp-staging-notebook-executor-service --desired-count 0

scale_up_notebook_staging:
	aws ecs update-service --profile staging --cluster horizonapp-staging --service solantisapp-staging-notebook-executor-service --desired-count 1

scale_down_notebook_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service solantisapp-prod-notebook-executor-service --desired-count 0

scale_up_notebook_prod:
	aws ecs update-service --profile prod --cluster horizonapp-prod --service solantisapp-prod-notebook-executor-service --desired-count 1

check_notebook_task_count_staging:
	@aws ecs describe-services --profile staging --cluster horizonapp-staging --services solantisapp-staging-notebook-executor-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'

check_notebook_task_count_prod:
	@aws ecs describe-services --profile prod --cluster horizonapp-prod --services solantisapp-prod-notebook-executor-service --query 'services[0].[runningCount,desiredCount]' --output text | awk '{print "Running: " $$1 " | Desired: " $$2}'

REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)

# Target group ARNs, ALB subnets and security groups (git-ignored, copy from .env.infra.example)
-include $(REPO_ROOT)/backend/.env.infra

# API start/stop — creates ALB + HTTPS + Route53 + scales ECS up, or tears it all down
start_api_staging:
	@MGMT_AWS_ACCESS_KEY_ID=$$(aws configure get aws_access_key_id --profile mgmt) \
	  MGMT_AWS_SECRET_ACCESS_KEY=$$(aws configure get aws_secret_access_key --profile mgmt) \
	  AWS_PROFILE=staging \
	  STAGING_API_TARGET_GROUP_ARN=$(STAGING_API_TARGET_GROUP_ARN) \
	  ALB_SUBNETS="$(STAGING_ALB_SUBNETS)" \
	  ALB_SECURITY_GROUPS="$(STAGING_ALB_SECURITY_GROUPS)" \
	  bash $(REPO_ROOT)/.github/scripts/configure-staging-api-alb.sh
	aws ecs update-service --profile staging --cluster horizonapp-staging --service horizonapp-staging-api-service --desired-count 1

stop_api_staging:
	@MGMT_AWS_ACCESS_KEY_ID=$$(aws configure get aws_access_key_id --profile mgmt) \
	  MGMT_AWS_SECRET_ACCESS_KEY=$$(aws configure get aws_secret_access_key --profile mgmt) \
	  AWS_PROFILE=staging \
	  ECS_CLUSTER=horizonapp-staging \
	  ECS_SERVICE=horizonapp-staging-api-service \
	  bash $(REPO_ROOT)/.github/scripts/teardown-staging-api.sh

start_api_prod:
	@MGMT_AWS_ACCESS_KEY_ID=$$(aws configure get aws_access_key_id --profile mgmt) \
	  MGMT_AWS_SECRET_ACCESS_KEY=$$(aws configure get aws_secret_access_key --profile mgmt) \
	  AWS_PROFILE=prod \
	  ALB_NAME=horizonapp-prod-api-alb \
	  STAGING_API_HOSTNAME=api.solantis.app \
	  STAGING_API_TARGET_GROUP_ARN=$(PROD_API_TARGET_GROUP_ARN) \
	  ALB_SUBNETS="$(PROD_ALB_SUBNETS)" \
	  ALB_SECURITY_GROUPS="$(PROD_ALB_SECURITY_GROUPS)" \
	  bash $(REPO_ROOT)/.github/scripts/configure-staging-api-alb.sh
	aws ecs update-service --profile prod --cluster horizonapp-prod --service horizonapp-prod-api-service --desired-count 1

stop_api_prod:
	@MGMT_AWS_ACCESS_KEY_ID=$$(aws configure get aws_access_key_id --profile mgmt) \
	  MGMT_AWS_SECRET_ACCESS_KEY=$$(aws configure get aws_secret_access_key --profile mgmt) \
	  AWS_PROFILE=prod \
	  ALB_NAME=horizonapp-prod-api-alb \
	  STAGING_API_HOSTNAME=api.solantis.app \
	  ECS_CLUSTER=horizonapp-prod \
	  ECS_SERVICE=horizonapp-prod-api-service \
	  bash $(REPO_ROOT)/.github/scripts/teardown-staging-api.sh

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

# ALB Commands
# Print ARN, DNS name and state of the staging ALB (or "ALB not found" if deleted)
check_alb_staging:
	@aws elbv2 describe-load-balancers --profile staging \
	  --names horizonapp-staging-api-alb \
	  --query 'LoadBalancers[0].{ARN:LoadBalancerArn,DNS:DNSName,State:State.Code}' \
	  --output table 2>/dev/null || echo "ALB not found"

# Print ARN, DNS name and state of the prod ALB (or "ALB not found" if deleted)
check_alb_prod:
	@aws elbv2 describe-load-balancers --profile prod \
	  --names horizonapp-prod-api-alb \
	  --query 'LoadBalancers[0].{ARN:LoadBalancerArn,DNS:DNSName,State:State.Code}' \
	  --output table 2>/dev/null || echo "ALB not found"
