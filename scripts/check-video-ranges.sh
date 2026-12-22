#!/usr/bin/env bash
# Checks that a guide video answers the way an iPhone needs (#234). Safari on
# iOS first asks for two bytes (Range: bytes=0-1) and plays only if it gets
# 206 Partial Content with Content-Range back; Accept-Ranges: bytes tells it
# that seeking works. Desktop browsers accept a plain 200, so a video can
# play everywhere but iPhone.
#
#   ./scripts/check-video-ranges.sh                       talks.mp4 on setsunaya.com
#   ./scripts/check-video-ranges.sh https://setsunaya.com/static/video/guides/energy.mp4
set -euo pipefail

URL="${1:-https://setsunaya.com/static/video/guides/talks.mp4}"
UA='AppleCoreMedia/1.0.0 (iPhone; U; CPU OS 18_2 like Mac OS X; en_us)'

headers() {   # headers <range>: the response headers, lower-cased names
  curl -sS -o /dev/null -D - -A "$UA" -H "Range: bytes=$1" "$URL" \
    | tr -d '\r' | awk -F': ' 'NR==1 {print; next} NF>1 {print tolower($1) ": " $2}'
}

fail=0
check() {   # check <what> <grep pattern> <headers>
  if grep -qiE "$2" <<<"$3"; then echo "  ok    $1"; else echo "  FAIL  $1"; fail=1; fi
}

echo "$URL"
first=$(headers 0-1)
check "206 for the first two bytes" '^HTTP/[0-9.]+ 206' "$first"
check "Content-Range: bytes 0-1/<size>" '^content-range: bytes 0-1/[0-9]+$' "$first"
check "Content-Length: 2" '^content-length: 2$' "$first"
check "Accept-Ranges: bytes" '^accept-ranges: bytes$' "$first"
check "Content-Type: video/mp4" '^content-type: video/mp4' "$first"

middle=$(headers 1000-1999)
check "206 for a range in the middle" '^HTTP/[0-9.]+ 206' "$middle"
check "Content-Range: bytes 1000-1999/<size>" '^content-range: bytes 1000-1999/[0-9]+$' "$middle"

exit $fail
