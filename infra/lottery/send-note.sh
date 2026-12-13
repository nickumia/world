#!/usr/bin/env bash
# Send something outside the 5am schedule, by invoking the daily_numbers lambda.
#
#   send-note.sh today                         send today's email again, to everyone
#   send-note.sh note "Text" [options]         a short email with just this note
#   send-note.sh note - [options] < note.txt   the note from a file (blank lines = paragraphs)
#
# Options for note:
#   --subject "..."   subject after "nickumia's Picks ·" (and the note's title)
#   --with-today      put the note on top of today's email and send that instead
#   --dry-run         build it and print the text; nothing is sent
#
# Needs AWS credentials that may invoke the function, e.g.
#   AWS_PROFILE=setsuna-lambda infra/lottery/send-note.sh today
# The note goes only to the lambda (not to GitHub or any log), and it never
# touches the daily "already sent" marker, so the 5am email still goes out.
set -euo pipefail

FUNCTION=daily_numbers
REGION=us-east-1

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

[ $# -ge 1 ] || usage 1
mode=$1; shift
dry=false subject="" with_today=false text=""
case "$mode" in
  today) ;;
  note)
    [ $# -ge 1 ] || usage 1
    text=$1; shift
    [ "$text" = "-" ] && text=$(cat)
    ;;
  -h|--help) usage ;;
  *) usage 1 ;;
esac
while [ $# -gt 0 ]; do
  case "$1" in
    --subject) subject=$2; shift 2 ;;
    --with-today) with_today=true; shift ;;
    --dry-run) dry=true; shift ;;
    *) usage 1 ;;
  esac
done

payload=$(MODE=$mode TEXT=$text SUBJECT=$subject WITH=$with_today DRY=$dry python3 -c '
import json, os
e = {"force": True} if os.environ["MODE"] == "today" else {"note": os.environ["TEXT"]}
if os.environ["SUBJECT"]: e["subject"] = os.environ["SUBJECT"]
if os.environ["WITH"] == "true": e["with_daily"] = True
if os.environ["DRY"] == "true": e["dry_run"] = True
print(json.dumps(e))')

out=$(mktemp)
trap 'rm -f "$out"' EXIT
aws lambda invoke --function-name "$FUNCTION" --region "$REGION" \
  --cli-binary-format raw-in-base64-out --payload "$payload" "$out" >/dev/null
python3 - "$out" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
if "errorMessage" in r:
    sys.exit("Failed: " + r["errorMessage"])
if "text" in r:                     # dry run
    print(r["text"])
else:
    print(("Sent: " if r.get("sent") else "Not sent: ") + (r.get("subject") or r.get("reason", "")))
if r.get("problems"):
    print("Missing from it:", ", ".join(r["problems"]))
EOF
