#!/usr/bin/env bash
# Local preview of the whole site, private tools included, without deploying:
#   - scripts/dev-api.py: the real lambda on :5000, data in .dev-data/
#   - astro dev on :4321, pointed at it, with Google sign-in skipped
# Ctrl-C stops both. Nothing here talks to AWS or Google. With
# STRIPE_SANDBOX_KEY set, /subscribe, /join and /requests also work, against
# your Stripe sandbox (infra/billing/README.md, "Run it locally").
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f build/nutrition_knowledge.json ] || npm run nutrition
npm run tools-css

if (exec 3<>/dev/tcp/127.0.0.1/5000) 2>/dev/null; then
  echo "Port 5000 is in use (an earlier dev:local still running?). Stop it with: npx astro dev stop; pkill -f scripts/dev-api.py" >&2
  exit 1
fi
python3 scripts/dev-api.py "$@" &
api=$!
trap 'kill $api 2>/dev/null; npx astro dev stop >/dev/null 2>&1 || true' EXIT INT TERM

API_ENDPOINT=http://localhost:5000/tracker EMAIL_QUERY_ENDPOINT=http://localhost:5000 BILLING_ENDPOINT=http://localhost:5000/billing DEV_NO_AUTH=1 npx astro dev
# Astro 7 backgrounds the dev server when there's no terminal; if it did,
# follow its logs so Ctrl-C still stops both.
if npx astro dev status 2>/dev/null | grep -q background; then
  npx astro dev logs --follow
fi
