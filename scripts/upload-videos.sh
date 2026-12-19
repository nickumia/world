#!/usr/bin/env bash
# Upload the guide videos (npm run videos -> build/video/guides/) to the
# site bucket's /static/video/guides/. Run by the Guide videos workflow on
# main, with the same main-only deploy role as scripts/deploy.sh; the videos
# never go in the repo. Like deploy.sh, it never deletes anything.
#
#   BUCKET=offline.kamutiv.com ./scripts/upload-videos.sh
#   DRY_RUN=1 ./scripts/upload-videos.sh       to only print what would happen
set -euo pipefail

BUCKET="${BUCKET:-offline.kamutiv.com}"
SRC="${SRC:-build/video/guides}"
DRY="${DRY_RUN:+--dryrun}"

[ -d "$SRC" ] || { echo "no $SRC/ - run 'npm run videos -- <tool>' first" >&2; exit 1; }

# Types set so browsers play the .mp4 and show the .vtt captions; a short
# cache, so a rebuilt video shows up within minutes.
put() {   # put <ext> <content-type>
  find "$SRC" -maxdepth 1 -type f -name "*.$1" -print0 | while IFS= read -r -d '' file; do
    key="static/video/guides/$(basename "$file")"
    aws s3 cp $DRY "$file" "s3://$BUCKET/$key" --content-type "$2" \
      --cache-control "max-age=300" --only-show-errors
    echo "video: /$key"
  done
}
put mp4 "video/mp4"
put vtt "text/vtt; charset=utf-8"
put jpg "image/jpeg"
