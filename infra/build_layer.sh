#!/usr/bin/env bash
# Builds <stack>/build/layer/python/ from <stack>/requirements.lock for a
# Lambda runtime (Linux x86_64, the given Python version), for Terraform to
# zip into the stack's deps layer. Each stack's own build_layer.sh calls this
# with its runtime's version; CI runs that before every plan. Binary wheels
# only, so nothing is compiled here. The lock lists every package, so the
# Python running pip (which may be older) has no say in what goes in.
#   usage: infra/build_layer.sh <stack dir> <python version, e.g. 3.15>
set -euo pipefail
dir=$1 py=$2
rm -rf "$dir/build/layer"
python3 -m pip install --quiet --disable-pip-version-check --no-compile --only-binary=:all: \
  --platform manylinux2014_x86_64 --implementation cp --python-version "$py" \
  --target "$dir/build/layer/python" --no-deps --ignore-requires-python \
  --require-hashes -r "$dir/requirements.lock"
echo "built $(du -sh "$dir/build/layer" | cut -f1) in $dir/build/layer (python $py)"
