#!/usr/bin/env bash
# Create horizonapp-staging-api-alb if missing, then ensure HTTPS:443 (forward to ECS),
# HTTP:80 -> HTTPS redirect, and Route 53 alias for STAGING_API_HOSTNAME.
# Route 53 is in the management account — requires MGMT_AWS_ACCESS_KEY_ID / MGMT_AWS_SECRET_ACCESS_KEY.
# ALB/ACM use the default credentials (staging account, set by GitHub Actions configure-aws-credentials).
set -euo pipefail

AWS_REGION="${AWS_REGION:-us-east-1}"
STAGING_API_HOSTNAME="${STAGING_API_HOSTNAME:-api-staging.solantis.app}"
STAGING_API_TARGET_GROUP_ARN="${STAGING_API_TARGET_GROUP_ARN:?Set STAGING_API_TARGET_GROUP_ARN}"
ALB_NAME="${ALB_NAME:-horizonapp-staging-api-alb}"
ROUTE53_HOSTED_ZONE_ID="${ROUTE53_HOSTED_ZONE_ID:-Z0260666GH2FS6L7AY0F}"

MGMT_AWS_ACCESS_KEY_ID="${MGMT_AWS_ACCESS_KEY_ID:?Set MGMT_AWS_ACCESS_KEY_ID (management account)}"
MGMT_AWS_SECRET_ACCESS_KEY="${MGMT_AWS_SECRET_ACCESS_KEY:?Set MGMT_AWS_SECRET_ACCESS_KEY (management account)}"

# Space-separated ids, from GitHub repo variables in CI and backend/.env.infra locally
ALB_SUBNETS=(${ALB_SUBNETS:?Set ALB_SUBNETS})
ALB_SECURITY_GROUPS=(${ALB_SECURITY_GROUPS:?Set ALB_SECURITY_GROUPS})

# Strip trailing dot and optional dualstack. prefix so ELB vs Route 53 alias match.
normalize_dns_name() {
  local x="${1%.}"
  x="${x#dualstack.}"
  echo "$x"
}

# --- ALB (staging account credentials) ---

alb_arn=$(aws elbv2 describe-load-balancers \
  --names "$ALB_NAME" \
  --region "$AWS_REGION" \
  --query 'LoadBalancers[0].LoadBalancerArn' \
  --output text 2>/dev/null || echo "")

if [ -z "$alb_arn" ] || [ "$alb_arn" = "None" ]; then
  echo "ALB not found — creating..."
  alb_arn=$(aws elbv2 create-load-balancer \
    --name "$ALB_NAME" \
    --subnets "${ALB_SUBNETS[@]}" \
    --security-groups "${ALB_SECURITY_GROUPS[@]}" \
    --scheme internet-facing --type application --ip-address-type ipv4 \
    --region "$AWS_REGION" \
    --query 'LoadBalancers[0].LoadBalancerArn' --output text)

  echo "Waiting for ALB to become active..."
  aws elbv2 wait load-balancer-available --load-balancer-arns "$alb_arn" --region "$AWS_REGION"
  echo "ALB created: $alb_arn"
else
  echo "ALB already exists — $alb_arn"
fi

alb_info=$(aws elbv2 describe-load-balancers \
  --load-balancer-arns "$alb_arn" \
  --region "$AWS_REGION" \
  --output json)
alb_dns=$(echo "$alb_info" | jq -r '.LoadBalancers[0].DNSName')
alb_canonical_zone=$(echo "$alb_info" | jq -r '.LoadBalancers[0].CanonicalHostedZoneId')

echo "ALB DNS: $alb_dns"

# --- Listeners (staging account credentials) ---

listener_json=$(aws elbv2 describe-listeners \
  --load-balancer-arn "$alb_arn" \
  --region "$AWS_REGION" \
  --output json)

l443=$(echo "$listener_json" | jq -r '.Listeners[] | select(.Port == 443) | .ListenerArn' | head -n1)
l443=${l443:-}
l80=$(echo "$listener_json" | jq -r '.Listeners[] | select(.Port == 80) | .ListenerArn' | head -n1)
l80=${l80:-}
action80=$(echo "$listener_json" | jq -r '.Listeners[] | select(.Port == 80) | .DefaultActions[0].Type' | head -n1)
action80=${action80:-}

# --- HTTPS :443 forward ---
if [ -z "$l443" ] || [ "$l443" = "null" ]; then
  cert_filter="CertificateSummaryList[?DomainName=='${STAGING_API_HOSTNAME}' || DomainName=='*.solantis.app' || contains(SubjectAlternativeNameSummaries, '${STAGING_API_HOSTNAME}')]"
  match_count=$(aws acm list-certificates \
    --region "$AWS_REGION" \
    --certificate-statuses ISSUED \
    --query "length(${cert_filter})" \
    --output text)

  if [ "${match_count:-0}" = "0" ] || [ -z "${match_count:-}" ]; then
    echo "❌ No issued ACM certificate found for ${STAGING_API_HOSTNAME} (or *.solantis.app)."
    exit 1
  fi
  if [ "$match_count" != "1" ]; then
    echo "❌ Expected exactly one matching ACM certificate, found ${match_count}."
    exit 1
  fi

  cert_arn=$(aws acm list-certificates \
    --region "$AWS_REGION" \
    --certificate-statuses ISSUED \
    --query "${cert_filter}.CertificateArn | [0]" \
    --output text)
  echo "Creating HTTPS:443 listener (certificate $cert_arn)..."
  aws elbv2 create-listener \
    --load-balancer-arn "$alb_arn" \
    --region "$AWS_REGION" \
    --protocol HTTPS \
    --port 443 \
    --ssl-policy ELBSecurityPolicy-TLS13-1-2-2021-06 \
    --certificates "CertificateArn=${cert_arn}" \
    --default-actions "Type=forward,TargetGroupArn=${STAGING_API_TARGET_GROUP_ARN}"
else
  echo "HTTPS:443 listener already present — skipping ($l443)"
fi

# --- HTTP :80 redirect ---
redirect_json=$(mktemp)
trap 'rm -f "$redirect_json"' EXIT
cat >"$redirect_json" <<EOF
[
  {
    "Type": "redirect",
    "RedirectConfig": {
      "Protocol": "HTTPS",
      "Port": "443",
      "Host": "#{host}",
      "Path": "/#{path}",
      "Query": "#{query}",
      "StatusCode": "HTTP_301"
    }
  }
]
EOF

if [ -z "$l80" ] || [ "$l80" = "null" ]; then
  echo "Creating HTTP:80 redirect listener..."
  aws elbv2 create-listener \
    --load-balancer-arn "$alb_arn" \
    --region "$AWS_REGION" \
    --protocol HTTP \
    --port 80 \
    --default-actions "file://$redirect_json"
elif [ "$action80" = "forward" ]; then
  echo "HTTP:80 is forward — switching to HTTPS redirect..."
  aws elbv2 modify-listener \
    --listener-arn "$l80" \
    --region "$AWS_REGION" \
    --default-actions "file://$redirect_json"
else
  echo "HTTP:80 already redirects — skipping"
fi

# --- Route 53 alias (management account credentials) ---

record_name="${STAGING_API_HOSTNAME}."

existing=$(AWS_ACCESS_KEY_ID="$MGMT_AWS_ACCESS_KEY_ID" \
  AWS_SECRET_ACCESS_KEY="$MGMT_AWS_SECRET_ACCESS_KEY" \
  aws route53 list-resource-record-sets \
    --hosted-zone-id "$ROUTE53_HOSTED_ZONE_ID" \
    --query "ResourceRecordSets[?Name=='${record_name}'] | [0]" \
    --output json)

cur_dns=""
cur_hz=""
if [ "$existing" != "null" ] && [ -n "$existing" ]; then
  cur_dns=$(echo "$existing" | jq -r '.AliasTarget.DNSName // empty')
  cur_hz=$(echo "$existing" | jq -r '.AliasTarget.HostedZoneId // empty')
fi

want_dns_norm=$(normalize_dns_name "$alb_dns")
cur_dns_norm=$(normalize_dns_name "${cur_dns:-}")

if [ -n "$cur_dns" ] && [ "$cur_dns_norm" = "$want_dns_norm" ] && [ "$cur_hz" = "$alb_canonical_zone" ]; then
  echo "Route 53 alias ${record_name} already points at this ALB — skipping"
else
  if [ -z "$cur_dns" ]; then
    echo "Route 53: no alias yet for ${record_name} — creating"
  else
    echo "Route 53: alias out of date — updating (${cur_dns:-none} -> $alb_dns)"
  fi

  change_batch=$(jq -n \
    --arg name "$record_name" \
    --arg dns "$alb_dns" \
    --arg hz "$alb_canonical_zone" \
    '{
      Comment: "UPSERT staging API alias",
      Changes: [{
        Action: "UPSERT",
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

  change_id=$(AWS_ACCESS_KEY_ID="$MGMT_AWS_ACCESS_KEY_ID" \
    AWS_SECRET_ACCESS_KEY="$MGMT_AWS_SECRET_ACCESS_KEY" \
    aws route53 change-resource-record-sets \
      --hosted-zone-id "$ROUTE53_HOSTED_ZONE_ID" \
      --change-batch "$change_batch" \
      --query 'ChangeInfo.Id' \
      --output text)

  AWS_ACCESS_KEY_ID="$MGMT_AWS_ACCESS_KEY_ID" \
    AWS_SECRET_ACCESS_KEY="$MGMT_AWS_SECRET_ACCESS_KEY" \
    aws route53 wait resource-record-sets-changed --id "$change_id"
  echo "Route 53 change applied: $change_id"
fi

echo "✅ Staging ALB configured for https://${STAGING_API_HOSTNAME}/"
