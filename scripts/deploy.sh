#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=/dev/null
source "$ROOT/scripts/load-env.sh"

for cmd in aws docker terraform; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required tool: $cmd" >&2; exit 1; }
done
: "${AWS_REGION:?AWS_REGION is not set (check your .env)}"

aws sts get-caller-identity >/dev/null 2>&1 || {
  echo "AWS credentials are not working. Check AWS_PROFILE in .env." >&2
  exit 1
}

echo "==> Terraform init"
terraform -chdir=infra init -input=false

echo "==> Creating the image repository"
terraform -chdir=infra apply -target=aws_ecr_repository.app -auto-approve

echo "==> Building and pushing the image"
REPO="$(terraform -chdir=infra output -raw ecr_repository_url)"
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${REPO%%/*}"
docker build -t "$REPO:latest" ./betting
docker push "$REPO:latest"

echo "==> Creating the rest of the infrastructure (you will be asked to confirm)"
terraform -chdir=infra apply

echo
echo "Deployed. URL: $(terraform -chdir=infra output -raw alb_url)"
echo "Remember to run scripts/destroy.sh when you are done."