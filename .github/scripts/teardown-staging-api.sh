#!/usr/bin/env bash
# Tear down staging API resources: scale ECS to 0, delete Route 53 alias, delete ALB.
# Route 53 is in the management account — requires MGMT_AWS_ACCESS_KEY_ID / MGMT_AWS_SECRET_ACCESS_KEY.
# ALB/ECS use the default credentials (staging account, set by GitHub Actions configure-aws-credentials).
set -euo pipefail

AWS_REGION="${AWS_REGION:-us-east-1}"
ECS_CLUSTER="${ECS_CLUSTER:?Set ECS_CLUSTER}"
ECS_SERVICE="${ECS_SERVICE:?Set ECS_SERVICE}"
ALB_NAME="${ALB_NAME:-horizonapp-staging-api-alb}"
STAGING_API_HOSTNAME="${STAGING_API_HOSTNAME:-api-staging.solantis.app}"
ROUTE53_HOSTED_ZONE_ID="${ROUTE53_HOSTED_ZONE_ID:-Z0260666GH2FS6L7AY0F}"

MGMT_AWS_ACCESS_KEY_ID="${MGMT_AWS_ACCESS_KEY_ID:?Set MGMT_AWS_ACCESS_KEY_ID (management account)}"
MGMT_AWS_SECRET_ACCESS_KEY="${MGMT_AWS_SECRET_ACCESS_KEY:?Set MGMT_AWS_SECRET_ACCESS_KEY (management account)}"

# --- Scale ECS to 0 ---

aws ecs update-service \
  --cluster "$ECS_CLUSTER" \
  --service "$ECS_SERVICE" \
  --desired-count 0 \
  --region "$AWS_REGION"
echo "ECS service scaled down to 0"

# --- Delete Route 53 alias ---

record_name="${STAGING_API_HOSTNAME}."

existing=$(AWS_ACCESS_KEY_ID="$MGMT_AWS_ACCESS_KEY_ID" \
  AWS_SECRET_ACCESS_KEY="$MGMT_AWS_SECRET_ACCESS_KEY" \
  aws route53 list-resource-record-sets \
    --hosted-zone-id "$ROUTE53_HOSTED_ZONE_ID" \
    --query "ResourceRecordSets[?Name=='${record_name}' && Type=='A'] | [0]" \
    --output json)

if [ "$existing" != "null" ] && [ -n "$existing" ]; then
  alias_dns=$(echo "$existing" | jq -r '.AliasTarget.DNSName // empty')
  alias_hz=$(echo "$existing" | jq -r '.AliasTarget.HostedZoneId // empty')

  if [ -n "$alias_dns" ] && [ -n "$alias_hz" ]; then
    change_batch=$(jq -n \
      --arg name "$record_name" \
      --arg dns "$alias_dns" \
      --arg hz "$alias_hz" \
      '{
        Comment: "DELETE staging API alias (teardown)",
        Changes: [{
          Action: "DELETE",
          ResourceRecordSet: {
            Name: $name,
            Type: "A",
            AliasTarget: {
              HostedZoneId: $hz,
              DNSName: $dns,
              EvaluateTargetHealth: true
            }
          }
        }]
      }')

    AWS_ACCESS_KEY_ID="$MGMT_AWS_ACCESS_KEY_ID" \
      AWS_SECRET_ACCESS_KEY="$MGMT_AWS_SECRET_ACCESS_KEY" \
      aws route53 change-resource-record-sets \
        --hosted-zone-id "$ROUTE53_HOSTED_ZONE_ID" \
        --change-batch "$change_batch"
    echo "Route 53 alias deleted"
  else
    echo "Route 53 record exists but is not an alias — skipping"
  fi
else
  echo "Route 53 alias not found — nothing to delete"
fi

# --- Delete ALB ---

alb_arn=$(aws elbv2 describe-load-balancers \
  --names "$ALB_NAME" \
  --region "$AWS_REGION" \
  --query 'LoadBalancers[0].LoadBalancerArn' \
  --output text 2>/dev/null || echo "")

if [ -n "$alb_arn" ] && [ "$alb_arn" != "None" ]; then
  aws elbv2 delete-load-balancer --load-balancer-arn "$alb_arn" --region "$AWS_REGION"
  echo "ALB deleted: $alb_arn"
else
  echo "ALB not found — nothing to delete"
fi

echo "✅ Staging API teardown complete"
