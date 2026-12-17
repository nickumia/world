#!/usr/bin/env bash
# The deps layer for the tools lambda (python3.15, as in s3_tracker.tf).
# Run before a local `terraform plan`; CI runs it before every plan.
exec "$(dirname "$0")/../build_layer.sh" "$(dirname "$0")" 3.15
