#!/usr/bin/env bash
# Build a stack's Lambda zip the way its Terraform does, and push the code by
# hand. Use it only when Terraform can't run.
#
#   AWS_PROFILE=setsuna-lambda scripts/deploy-lambda.sh lottery
#   DRY_RUN=1 scripts/deploy-lambda.sh lifegrowth     # build and list the zip, upload nothing
#
# Stacks: lifegrowth, email-query, lottery.
#
# Only the code changes. Env vars, runtime, memory, IAM and API routes stay as
# Terraform last set them, so a change that needs a new env var or permission
# still has to wait for an apply. The next apply may re-upload the same code;
# that's harmless.
set -euo pipefail

stack="${1:-}"
root="$(cd "$(dirname "$0")/.." && pwd)"
dir="$root/infra/$stack"

case "$stack" in
  lifegrowth)  fn=life_tracker_api; files=(lambda_function.py) ;;
  # Passaround's lambda, from its package (npm install). Its handler is
  # passaround.lambda_handler, set by the first apply after it moved out.
  email-query) fn=email_query_api;  dir="$root/node_modules/passaround/api"; files=(passaround.py) ;;
  # Same list Terraform zips: local.modules in infra/lottery/main.tf.
  lottery)     fn=daily_numbers
               mapfile -t files < <(grep -m1 -E '^\s*modules\s*=' "$dir/main.tf" | grep -oE '"[^"]+\.py"' | tr -d '"') ;;
  *) echo "usage: $0 lifegrowth|email-query|lottery" >&2; exit 2 ;;
esac
[ ${#files[@]} -gt 0 ] || { echo "no files found for $stack" >&2; exit 1; }

export AWS_REGION="${AWS_REGION:-us-east-1}"
out="$(mktemp -d)"; trap 'rm -rf "$out"' EXIT
zipfile="$out/$fn.zip"

# -j: files at the zip root (as archive_file does); -X: no extra attributes.
(cd "$dir" && zip -q -j -X "$zipfile" "${files[@]}")
python3 -c 'import sys; [compile(open(f).read(), f, "exec") for f in sys.argv[1:]]' "${files[@]/#/$dir/}"  # syntax check, writes nothing
unzip -l "$zipfile"

if [ -n "${DRY_RUN:-}" ]; then echo "DRY_RUN: not uploading to $fn"; exit 0; fi

echo "uploading to $fn ($AWS_REGION, profile ${AWS_PROFILE:-default})"
aws lambda update-function-code --function-name "$fn" --zip-file "fileb://$zipfile" \
  --query '[FunctionName,LastModified,CodeSha256]' --output text
aws lambda wait function-updated-v2 --function-name "$fn"
echo "done: $fn is running the new code"
