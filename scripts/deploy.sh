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
aws s3 sync $DRY --size-only "$DIST/static/" "s3://$BUCKET/static/"

# 2. Other assets (css/js/svg/pdf/...): normal sync.
aws s3 sync $DRY "$DIST/" "s3://$BUCKET/" --exclude "*.html" --exclude "static/*" --exclude "data/*"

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

# 3. Pages: extensionless keys served as HTML.
find "$DIST" -name '*.html' -print0 | while IFS= read -r -d '' file; do
  rel="${file#"$DIST"/}"
  key="${rel%.html}"
  aws s3 cp $DRY "$file" "s3://$BUCKET/$key" \
    --content-type "text/html; charset=utf-8" --cache-control "max-age=300" --only-show-errors
  echo "page: /$key"
done
# S3 website index + error documents need the .html keys too.
for doc in index error; do
  aws s3 cp $DRY "$DIST/$doc.html" "s3://$BUCKET/$doc.html" \
    --content-type "text/html; charset=utf-8" --cache-control "max-age=300" --only-show-errors
done

if [ -n "${CLOUDFRONT_DISTRIBUTION_ID:-}" ] && [ -z "$DRY" ]; then
  aws cloudfront create-invalidation --distribution-id "$CLOUDFRONT_DISTRIBUTION_ID" --paths '/*' >/dev/null
  echo "cloudfront: invalidated /*"
fi
