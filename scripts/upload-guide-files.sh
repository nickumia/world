#!/usr/bin/env bash
# Upload the guides' generated files to the site bucket. Neither is kept in
# the repo; GitHub builds them and runs this on main, with the same main-only
# deploy role as scripts/deploy.sh. Like deploy.sh, it never deletes anything.
#
#   build/screenshots/guides/<tool>/*.png -> /static/img/guides/<tool>/   (npm run screenshots)
#   build/video/guides/*.{mp4,vtt,jpg}    -> /static/video/guides/        (npm run videos)
#
# Each part runs only if its folder exists, so each workflow uploads just
# what it built.
#
#   BUCKET=offline.kamutiv.com ./scripts/upload-guide-files.sh
#   DRY_RUN=1 ./scripts/upload-guide-files.sh     to only print what would happen
set -euo pipefail

BUCKET="${BUCKET:-offline.kamutiv.com}"
SHOTS="${SHOTS:-build/screenshots/guides}"
VIDEOS="${VIDEOS:-build/video/guides}"
DRY="${DRY_RUN:+--dryrun}"

# A short cache, so a retaken picture or rebuilt video shows up within minutes.
put() {   # put <file> <key> <content-type>
  aws s3 cp $DRY "$1" "s3://$BUCKET/$2" --content-type "$3" \
    --cache-control "max-age=300" --only-show-errors
  echo "upload: /$2"
}

if [ -d "$SHOTS" ]; then
  find "$SHOTS" -type f -name '*.png' -print0 | while IFS= read -r -d '' file; do
    put "$file" "static/img/guides/${file#"$SHOTS"/}" "image/png"
  done
fi

# Types set so browsers play the .mp4 and show the .vtt captions.
if [ -d "$VIDEOS" ]; then
  find "$VIDEOS" -maxdepth 1 -type f -print0 | while IFS= read -r -d '' file; do
    case "$file" in
      *.mp4) type="video/mp4" ;;
      *.vtt) type="text/vtt; charset=utf-8" ;;
      *.jpg) type="image/jpeg" ;;
      *) continue ;;
    esac
    put "$file" "static/video/guides/$(basename "$file")" "$type"
  done
fi
