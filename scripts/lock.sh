#!/usr/bin/env bash
# Rewrites the lock files CI installs from: exact versions, with checksums.
# Run after changing a requirements.txt, or now and then to pick up updates,
# then read the diff. Needs uv (https://docs.astral.sh/uv/).
#   usage: scripts/lock.sh            every requirements.lock
# Terraform's providers: `terraform init -upgrade` in the stack's folder, then
# commit its .terraform.lock.hcl.
set -euo pipefail
cd "$(dirname "$0")/.."

lock() {   # <folder> <uv options...>
  local dir=$1; shift
  { echo "# Made from requirements.txt by scripts/lock.sh. Don't edit by hand."
    uv pip compile --quiet --upgrade --no-header --generate-hashes "$@" "$dir/requirements.txt"
  } > "$dir/requirements.lock.new"
  mv "$dir/requirements.lock.new" "$dir/requirements.lock"
  echo "locked $dir"
}

for dir in infra/*/; do
  dir=${dir%/}
  if [ -f "$dir/requirements.txt" ]; then lock "$dir" --universal --python-version 3.12; fi
done
lock scripts/videos --python-version 3.12 --python-platform x86_64-manylinux_2_28 --torch-backend cpu
