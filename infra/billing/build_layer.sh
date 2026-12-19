#!/usr/bin/env bash
# The deps layer for the billing lambda (python3.12, as in main.tf).
# Run before a local `terraform plan`; CI runs it before every plan.
exec "$(dirname "$0")/../build_layer.sh" "$(dirname "$0")" 3.12
