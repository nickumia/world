#!/usr/bin/env bash
# Copy one stack's state from its Terraform Cloud workspace into the S3
# state bucket (#179). Run from this branch, after bootstrap.sh.
#
#   AWS_PROFILE=<admin profile> infra/bootstrap/migrate-state.sh lifegrowth
#
# Needs: `terraform login` (a Terraform Cloud token), Terraform 1.17.x, jq.
# Lock the workspace in Terraform Cloud first (Settings > Locking) so nothing
# applies there afterwards. Keeps a copy in ~/tfstate-backup-<date>/ and never
# overwrites a state that's already in the bucket.
set -euo pipefail

stack="${1:-}"
case "$stack" in
  site)                         ws=world-domains ;;
  lifegrowth|email-query|lottery) ws=$stack ;;
  *) echo "usage: $0 lifegrowth|email-query|lottery|site" >&2; exit 2 ;;
esac

dir="$(cd "$(dirname "$0")/.." && pwd)/$stack"
grep -q 'backend "s3"' "$dir/versions.tf" || { echo "$dir/versions.tf has no s3 backend: run this from the migration branch" >&2; exit 1; }
bucket=$(sed -nE 's/^ *bucket *= *"([^"]+)".*/\1/p' "$dir/versions.tf" | head -1)
key=$(sed -nE 's/^ *key *= *"([^"]+)".*/\1/p' "$dir/versions.tf" | head -1)

export AWS_REGION=us-east-1
tfv=$(terraform version | head -1)
[[ "$tfv" == "Terraform v1.17."* ]] || { echo "needs Terraform 1.17.x, found: $tfv" >&2; exit 1; }

if aws s3api head-object --bucket "$bucket" --key "$key" >/dev/null 2>&1; then
  echo "s3://$bucket/$key already exists; not overwriting it" >&2; exit 1
fi

backup_dir="$HOME/tfstate-backup-$(date +%F)"
mkdir -p -m 700 "$backup_dir"
backup="$backup_dir/$stack.tfstate"

# 1. Pull from Terraform Cloud, using a scratch config with only the cloud block.
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/main.tf" <<EOF
terraform {
  cloud {
    organization = "kamutiv"
    workspaces {
      name = "$ws"
    }
  }
}
EOF
(umask 077; cd "$tmp" && terraform init -input=false >/dev/null && terraform state pull > "$backup")
count=$(jq '[.resources[] | .instances | length] | add // 0' "$backup")
echo "pulled kamutiv/$ws: serial $(jq .serial "$backup"), $count resource instances -> $backup"
[ "$count" -gt 0 ] || { echo "empty state? stopping" >&2; exit 1; }

# 2. Push it to the S3 backend.
cd "$dir"
terraform init -input=false -reconfigure >/dev/null
terraform state push "$backup"
after=$(terraform state list | wc -l)
echo "s3://$bucket/$key now lists $after resources"
echo "Next: the pull request's CI plan for $stack should say 'No changes'."
