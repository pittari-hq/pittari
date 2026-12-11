#!/bin/sh
# Builds the upload server and puts it on AWS, or updates it. Needs the AWS CLI, signed in.
#   ./deploy.sh
#   ./deploy.sh ApiDomain=api.surrender.ai CertificateArn=arn:aws:acm:...
# Settings you don't pass keep their current value.
set -eu
cd "$(dirname "$0")"

STACK="${STACK:-surrender-uploads}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REGION="$(aws configure get region || true)"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$REGION}}"
[ -n "$REGION" ] || { echo "Set AWS_REGION first." >&2; exit 1; }
export AWS_REGION="$REGION"

printf 'Deploy "%s" to AWS account %s in %s? [y/N] ' "$STACK" "$ACCOUNT" "$REGION"
read -r answer
[ "$answer" = y ] || exit 1

npm run --silent build

# CloudFormation reads the function's code from S3.
CODE_BUCKET="surrender-code-$ACCOUNT-$REGION"
aws s3api head-bucket --bucket "$CODE_BUCKET" 2>/dev/null || aws s3 mb "s3://$CODE_BUCKET" --region "$REGION"

aws cloudformation package --template-file template.yaml --s3-bucket "$CODE_BUCKET" --output-template-file dist/packaged.yaml >/dev/null
aws cloudformation deploy --template-file dist/packaged.yaml --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND --no-fail-on-empty-changeset \
  ${1:+--parameter-overrides "$@"}
aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output text
