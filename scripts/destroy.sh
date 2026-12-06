#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=/dev/null
source "$ROOT/scripts/load-env.sh"

echo "==> Destroying everything created by this project (you will be asked to confirm)"
terraform -chdir=infra destroy

echo
echo "Done. Check the AWS console for leftovers (docs/aws-notes: leftover checklist) and the Billing page tomorrow."