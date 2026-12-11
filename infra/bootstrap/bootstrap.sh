#!/usr/bin/env bash
# Apply infra/bootstrap (state bucket, GitHub OIDC, CI roles) with admin
# credentials. Run once now, and again only when this stack changes (#179).
#
#   AWS_PROFILE=<admin profile> infra/bootstrap/bootstrap.sh
#
# First run: the bucket doesn't exist yet, so it applies with local state and
# then moves that state into the new bucket. Shows the plan and asks before
# applying, like `terraform apply`.
set -euo pipefail
cd "$(dirname "$0")"

: "${AWS_PROFILE:?set AWS_PROFILE to a profile with admin rights}"
export AWS_REGION=us-east-1
tfv=$(terraform version | head -1)
[[ "$tfv" == "Terraform v1.17."* ]] || { echo "needs Terraform 1.17.x, found: $tfv" >&2; exit 1; }

bucket=$(sed -nE 's/^ *bucket *= *"([^"]+)".*/\1/p' versions.tf | head -1)
echo "account: $(aws sts get-caller-identity --query Arn --output text)"
echo "state bucket: $bucket"

# An account can have only one provider per URL. Reuse one made outside this
# stack; one this stack already manages stays managed (passing its ARN in
# would make Terraform delete it). Call after `terraform init`.
oidc_args() {
  local oidc=""
  if ! terraform state list 2>/dev/null | grep -q '^aws_iam_openid_connect_provider\.github'; then
    oidc=$(aws iam list-open-id-connect-providers \
      --query "OpenIDConnectProviderList[?ends_with(Arn, '/token.actions.githubusercontent.com')].Arn | [0]" --output text)
    [ "$oidc" = None ] && oidc=""
  fi
  echo "GitHub OIDC provider: ${oidc:-managed here (created if missing)}" >&2
  args=(-input=false -var "github_oidc_provider_arn=$oidc")
}

head=$(aws s3api head-bucket --bucket "$bucket" 2>&1) && status=ok || status=$head

if [ "$status" = ok ] && [ ! -f terraform.tfstate ]; then
  terraform init -input=false -reconfigure
  oidc_args
  terraform apply "${args[@]}"
elif [ -f terraform.tfstate ] || grep -q '404' <<<"$status"; then
  # First run (or a first run that stopped partway: its local state is still here).
  trap 'rm -f backend_override.tf' EXIT
  printf 'terraform {\n  backend "local" {}\n}\n' > backend_override.tf
  terraform init -input=false -reconfigure
  oidc_args
  terraform apply "${args[@]}"
  rm backend_override.tf
  echo "moving state into s3://$bucket/bootstrap.tfstate"
  terraform init -input=false -migrate-state -force-copy
  aws s3api head-object --bucket "$bucket" --key bootstrap.tfstate >/dev/null
  rm -f terraform.tfstate terraform.tfstate.backup
else
  echo "can't use bucket $bucket: $status" >&2
  echo "A 403 means another AWS account owns that name: pick a new one and change it in" >&2
  echo "every infra/*/versions.tf, infra/bootstrap/variables.tf and .github/workflows/infra.yml." >&2
  exit 1
fi
terraform output
