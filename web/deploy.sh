#!/bin/sh
# Builds the web app and puts it on AWS, or updates it. Needs the AWS CLI, signed in.
#   ./deploy.sh
#   ./deploy.sh Domain=app.pittari.com CertificateArn=arn:aws:acm:us-east-1:...
# Settings you don't pass keep their current value.
set -eu
cd "$(dirname "$0")"

STACK="${STACK:-pittari-web}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REGION="$(aws configure get region || true)"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$REGION}}"
[ -n "$REGION" ] || { echo "Set AWS_REGION first." >&2; exit 1; }
export AWS_REGION="$REGION"

printf 'Deploy "%s" to AWS account %s in %s? [y/N] ' "$STACK" "$ACCOUNT" "$REGION"
read -r answer
[ "$answer" = y ] || exit 1

npm run --silent build

aws cloudformation deploy --template-file template.yaml --stack-name "$STACK" --no-fail-on-empty-changeset \
  ${1:+--parameter-overrides "$@"}
out() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
BUCKET="$(out BucketName)"
DISTRIBUTION="$(out DistributionId)"

# Files with a hash in their name never change, so browsers keep them. index.html is checked every time.
aws s3 sync dist/assets "s3://$BUCKET/assets" --cache-control "public, max-age=31536000, immutable"
aws s3 sync dist "s3://$BUCKET" --exclude "assets/*" --exclude index.html --cache-control "public, max-age=3600" --delete
aws s3 cp dist/index.html "s3://$BUCKET/index.html" --cache-control "no-cache"
aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION" --paths "/index.html" "/" >/dev/null
echo "Web app: https://$(out DistributionDomain)"
