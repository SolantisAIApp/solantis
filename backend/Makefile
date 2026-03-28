dev:
	poetry run uvicorn solantis_mvp.api.main:app --reload --env-file .env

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
	poetry run uvicorn solantis_mvp.api.main:app --reload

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
	poetry run uvicorn solantis_mvp.api.main:app --reload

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
	PYTHONPATH=src poetry run celery -A solantis_mvp.worker.celery_app:app worker -l info --concurrency=1 || { \
		echo; \
		echo 'Celery exited. If you saw Redis errors, start Redis or set REDIS_* in .env (see .env.example).'; \
		exit 1; \
	}

# start celery worker without .env file (uses code defaults)
start_celery_worker_clean:
	@echo 'Starting without .env (using code defaults)'
	PYTHONPATH=src poetry run celery -A solantis_mvp.worker.celery_app:app worker -l info --concurrency=1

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


# Create the staging ALB if it doesn't exist, then attach an HTTP:80 listener
# forwarding to the staging API target group. Idempotent — skips if ALB exists.
# Polls until the ALB reaches active state before attaching the listener.
create_alb_staging:
	@alb_arn=$$(aws elbv2 describe-load-balancers --profile staging \
	  --names horizonapp-staging-api-alb \
	  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo ""); \
	if [ -z "$$alb_arn" ] || [ "$$alb_arn" = "None" ]; then \
	  echo "ALB not found — creating..."; \
	  alb_arn=$$(aws elbv2 create-load-balancer --profile staging \
	    --name horizonapp-staging-api-alb \
	    --subnets subnet-0c07968d943e795ee subnet-0e261ad1f8e9a12d5 \
	    --security-groups sg-096a49881a619cd65 \
	    --scheme internet-facing --type application --ip-address-type ipv4 \
	    --query 'LoadBalancers[0].LoadBalancerArn' --output text); \
	  printf "Waiting for ALB to become active ["; \
	  elapsed=0; \
	  while true; do \
	    state=$$(aws elbv2 describe-load-balancers --profile staging \
	      --load-balancer-arns "$$alb_arn" \
	      --query 'LoadBalancers[0].State.Code' --output text 2>/dev/null); \
	    if [ "$$state" = "active" ]; then printf "] done (%ds)\n" "$$elapsed"; break; fi; \
	    printf "#"; elapsed=$$((elapsed+5)); sleep 5; \
	  done; \
	  aws elbv2 create-listener --profile staging \
	    --load-balancer-arn "$$alb_arn" \
	    --protocol HTTP --port 80 \
	    --default-actions 'Type=forward,TargetGroupArn=arn:aws:elasticloadbalancing:us-east-1:158040762597:targetgroup/horizonapp-staging-api-tg/d75214d671bf3a7a'; \
	  echo "ALB created: $$alb_arn"; \
	else \
	  echo "ALB already exists — skipping"; \
	fi

# Delete the staging ALB. The target group is kept — it is free and the ECS
# service has a fixed association with its ARN. Idempotent — skips if not found.
delete_alb_staging:
	@alb_arn=$$(aws elbv2 describe-load-balancers --profile staging \
	  --names horizonapp-staging-api-alb \
	  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo ""); \
	if [ -n "$$alb_arn" ] && [ "$$alb_arn" != "None" ]; then \
	  aws elbv2 delete-load-balancer --profile staging --load-balancer-arn "$$alb_arn"; \
	  echo "ALB deleted"; \
	else \
	  echo "ALB not found — nothing to delete"; \
	fi

# Create the prod ALB if it doesn't exist, then attach an HTTP:80 listener
# forwarding to the prod API target group. Idempotent — skips if ALB exists.
# Polls until the ALB reaches active state before attaching the listener.
create_alb_prod:
	@alb_arn=$$(aws elbv2 describe-load-balancers --profile prod \
	  --names horizonapp-prod-api-alb \
	  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo ""); \
	if [ -z "$$alb_arn" ] || [ "$$alb_arn" = "None" ]; then \
	  echo "ALB not found — creating..."; \
	  alb_arn=$$(aws elbv2 create-load-balancer --profile prod \
	    --name horizonapp-prod-api-alb \
	    --subnets subnet-0e04ec49ec9175678 subnet-0e2b27a48f203454a \
	    --security-groups sg-0385698d5b65957d2 \
	    --scheme internet-facing --type application --ip-address-type ipv4 \
	    --query 'LoadBalancers[0].LoadBalancerArn' --output text); \
	  printf "Waiting for ALB to become active ["; \
	  elapsed=0; \
	  while true; do \
	    state=$$(aws elbv2 describe-load-balancers --profile prod \
	      --load-balancer-arns "$$alb_arn" \
	      --query 'LoadBalancers[0].State.Code' --output text 2>/dev/null); \
	    if [ "$$state" = "active" ]; then printf "] done (%ds)\n" "$$elapsed"; break; fi; \
	    printf "#"; elapsed=$$((elapsed+5)); sleep 5; \
	  done; \
	  aws elbv2 create-listener --profile prod \
	    --load-balancer-arn "$$alb_arn" \
	    --protocol HTTP --port 80 \
	    --default-actions 'Type=forward,TargetGroupArn=arn:aws:elasticloadbalancing:us-east-1:840368272386:targetgroup/horizonapp-prod-api-tg/696a32d1b5a2353d'; \
	  echo "ALB created: $$alb_arn"; \
	else \
	  echo "ALB already exists — skipping"; \
	fi

# Delete the prod ALB. The target group is kept — it is free and the ECS
# service has a fixed association with its ARN. Idempotent — skips if not found.
delete_alb_prod:
	@alb_arn=$$(aws elbv2 describe-load-balancers --profile prod \
	  --names horizonapp-prod-api-alb \
	  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo ""); \
	if [ -n "$$alb_arn" ] && [ "$$alb_arn" != "None" ]; then \
	  aws elbv2 delete-load-balancer --profile prod --load-balancer-arn "$$alb_arn"; \
	  echo "ALB deleted"; \
	else \
	  echo "ALB not found — nothing to delete"; \
	fi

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
