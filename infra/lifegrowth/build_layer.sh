#!/usr/bin/env bash
# Builds build/layer/python/ from requirements.txt for the Lambda runtime
# (python3.15, x86_64): Terraform zips it into the deps layer. CI runs this
# before every plan; run it yourself before a local `terraform plan`.
# Binary wheels only, so nothing is compiled here.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build/layer
python3 -m pip install --quiet --disable-pip-version-check --no-compile --only-binary=:all: \
  --platform manylinux2014_x86_64 --implementation cp --python-version 3.15 \
  --target build/layer/python -r requirements.txt
echo "built $(du -sh build/layer | cut -f1) in infra/lifegrowth/build/layer"
