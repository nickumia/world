#!/usr/bin/env bash
# Upload dist/ to the S3 bucket behind CloudFront.
#
#   BUCKET=offline.kamutiv.com ./scripts/deploy.sh   (after `npm run build`)
#   DRY_RUN=1 ./scripts/deploy.sh                    to only print what would happen
#
# URL scheme (same as the old static_upload.sh):
#   dist/foo.html            -> s3://BUCKET/foo            (text/html)
#   dist/spiritualtech/1.html-> s3://BUCKET/spiritualtech/1
#   dist/index.html          -> s3://BUCKET/index.html AND s3://BUCKET/index
#   dist/error.html          -> s3://BUCKET/error.html AND s3://BUCKET/error (404 page)
#   everything else          -> same path
#
# Nothing is ever deleted from the bucket, so old URLs keep working.
# Optional: CLOUDFRONT_DISTRIBUTION_ID=... to invalidate the cache afterwards.
set -euo pipefail

BUCKET="${BUCKET:-offline.kamutiv.com}"
DIST="${DIST:-dist}"
DRY="${DRY_RUN:+--dryrun}"

[ -d "$DIST" ] || { echo "no $DIST/ - run 'npm run build' first" >&2; exit 1; }

# 1. Images: big and rarely change. Compare by size only so a fresh CI
#    checkout (new mtimes) doesn't re-upload ~100MB every time.
aws s3 sync $DRY --size-only "$DIST/static/" "s3://$BUCKET/static/" --exclude "video/*"

# 1a. Guide videos (npm run videos): compared by content, since a rebuilt
#     video can keep its size, and with their types set, so browsers play
#     the .mp4 and show the .vtt captions.
if [ -d "$DIST/static/video" ]; then
  aws s3 sync $DRY "$DIST/static/video/" "s3://$BUCKET/static/video/" --exclude "*" --include "*.mp4" --content-type "video/mp4" --only-show-errors
  aws s3 sync $DRY "$DIST/static/video/" "s3://$BUCKET/static/video/" --exclude "*" --include "*.vtt" --content-type "text/vtt; charset=utf-8" --only-show-errors
  aws s3 sync $DRY "$DIST/static/video/" "s3://$BUCKET/static/video/" --exclude "*.mp4" --exclude "*.vtt" --only-show-errors
fi

# 2. Other assets (css/js/svg/pdf/...): normal sync.
aws s3 sync $DRY "$DIST/" "s3://$BUCKET/" --exclude "*.html" --exclude "static/*" --exclude "data/*" --exclude "tools.css"

# 2a. The tool pages' stylesheet, gzipped (see 3): its URL carries a hash of
#     its contents (/tools.css?v=...), so browsers may keep it for a year.
if [ -f "$DIST/tools.css" ]; then
  gzip -9 -n -c "$DIST/tools.css" > "$DIST/tools.css.gz"
  aws s3 cp $DRY "$DIST/tools.css.gz" "s3://$BUCKET/tools.css" --content-encoding gzip \
    --content-type "text/css; charset=utf-8" --cache-control "max-age=31536000, immutable" --only-show-errors
  rm -f "$DIST/tools.css.gz"
  echo "css: /tools.css (gzip)"
fi

# 2b. Data files (JSON: the /nutrition USDA food catalog). Stored gzipped
#     (1.2 MB -> ~270 KB): CloudFront doesn't compress while caching is off
#     (Managed-CachingDisabled), and browsers unpack Content-Encoding: gzip
#     themselves. Browsers keep them a day; names carry a version
#     (usda-foods-v1.json), bumped when the format changes.
if [ -d "$DIST/data" ]; then
  find "$DIST/data" -type f -name '*.json' -print0 | while IFS= read -r -d '' file; do
    key="${file#"$DIST"/}"
    gzip -9 -n -c "$file" > "$file.gz"
    aws s3 cp $DRY "$file.gz" "s3://$BUCKET/$key" --content-encoding gzip \
      --content-type "application/json" --cache-control "max-age=86400" --only-show-errors
    rm -f "$file.gz"
    echo "data: /$key (gzip)"
  done
fi

# 3. Pages: extensionless keys served as HTML, stored gzipped like the data
#    files in 2b, because CloudFront doesn't compress while caching is off
#    (the tool pages shrink about 4x: /nutrition ~180 KB -> ~50 KB).
put_page() {   # put_page <file> <key>
  gzip -9 -n -c "$1" > "$1.gz"
  aws s3 cp $DRY "$1.gz" "s3://$BUCKET/$2" --content-encoding gzip \
    --content-type "text/html; charset=utf-8" --cache-control "max-age=300" --only-show-errors
  rm -f "$1.gz"
}
find "$DIST" -name '*.html' -print0 | while IFS= read -r -d '' file; do
  rel="${file#"$DIST"/}"
  key="${rel%.html}"
  put_page "$file" "$key"
  echo "page: /$key"
done
# S3 website index + error documents need the .html keys too.
for doc in index error; do
  put_page "$DIST/$doc.html" "$doc.html"
done

if [ -n "${CLOUDFRONT_DISTRIBUTION_ID:-}" ] && [ -z "$DRY" ]; then
  aws cloudfront create-invalidation --distribution-id "$CLOUDFRONT_DISTRIBUTION_ID" --paths '/*' >/dev/null
  echo "cloudfront: invalidated /*"
fi
