# Adopted in Phase 1 of MIGRATION.md from `terraform plan -generate-config-out`,
# tidied to match AWS exactly. Account IDs and ARNs stay out of the code.

# --- Hosted zones -----------------------------------------------------------

resource "aws_route53_zone" "kamutiv" {
  name    = "kamutiv.com"
  comment = "Temp redirect"
}

resource "aws_route53_zone" "setsunaya" {
  name    = "setsunaya.com"
  comment = "HostedZone created by Route53 Registrar"
}

# --- Names the site answers on ----------------------------------------------
# setsunaya.com is the main address. The kamutiv names stay until Phase 5;
# offline.kamutiv.com is kept because it is on the old certificate and
# links to it may exist outside the repo.

locals {
  primary = "setsunaya.com"
  names   = ["setsunaya.com", "www.setsunaya.com", "kamutiv.com", "www.kamutiv.com", "offline.kamutiv.com"]
}

# --- kamutiv.com records that point at the distribution ---------------------
# Keys match the import IDs: <name>_<type>.

locals {
  cloudfront_alias = {
    name = aws_cloudfront_distribution.site.domain_name
    zone = aws_cloudfront_distribution.site.hosted_zone_id
  }

  kamutiv_records = {
    # The apex aliases offline.kamutiv.com, which aliases CloudFront.
    "kamutiv.com_A" = {
      name       = "kamutiv.com"
      type       = "A"
      alias_name = "offline.kamutiv.com"
      alias_zone = aws_route53_zone.kamutiv.zone_id
    }
    "offline.kamutiv.com_A" = {
      name       = "offline.kamutiv.com"
      type       = "A"
      alias_name = local.cloudfront_alias.name
      alias_zone = local.cloudfront_alias.zone
    }
    # New in Phase 2: www.kamutiv.com had no record.
    "www.kamutiv.com_A" = {
      name       = "www.kamutiv.com"
      type       = "A"
      alias_name = local.cloudfront_alias.name
      alias_zone = local.cloudfront_alias.zone
    }
    "www.kamutiv.com_AAAA" = {
      name       = "www.kamutiv.com"
      type       = "AAAA"
      alias_name = local.cloudfront_alias.name
      alias_zone = local.cloudfront_alias.zone
    }
  }
}

resource "aws_route53_record" "kamutiv" {
  for_each = local.kamutiv_records

  zone_id = aws_route53_zone.kamutiv.zone_id
  name    = each.value.name
  type    = each.value.type

  alias {
    name                   = each.value.alias_name
    zone_id                = each.value.alias_zone
    evaluate_target_health = false
  }
}

# setsunaya.com and www.setsunaya.com point at the distribution
# (IPv6 is on, so A and AAAA).
resource "aws_route53_record" "setsunaya" {
  for_each = {
    for p in setproduct(["setsunaya.com", "www.setsunaya.com"], ["A", "AAAA"]) : "${p[0]}_${p[1]}" => p
  }

  zone_id = aws_route53_zone.setsunaya.zone_id
  name    = each.value[0]
  type    = each.value[1]

  alias {
    name                   = local.cloudfront_alias.name
    zone_id                = local.cloudfront_alias.zone
    evaluate_target_health = false
  }
}

# Google Search Console ownership of the setsunaya.com Domain property.
resource "aws_route53_record" "setsunaya_txt" {
  zone_id = aws_route53_zone.setsunaya.zone_id
  name    = "setsunaya.com"
  type    = "TXT"
  ttl     = 300
  records = ["google-site-verification=NTOWETk4y0KKP2wuTdVgfRGOA1YhYqIwyVBrnbbgMr8"]
}

# --- Domain registrations --------------------------------------------------
# Not managed here on purpose. Plan output prints the whole registration,
# contacts included, and this repo's Actions logs are public. Auto-renew,
# transfer lock and privacy protection are set in the Route 53 console.

# --- Certificate (us-east-1, for CloudFront) --------------------------------

# Changing the names forces a new certificate. create_before_destroy issues
# and validates the new one, moves CloudFront to it, then deletes the old one.
resource "aws_acm_certificate" "site" {
  domain_name               = local.primary
  subject_alternative_names = [for n in local.names : n if n != local.primary]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "cert_validation" {
  for_each = { for o in aws_acm_certificate.site.domain_validation_options : o.domain_name => o }

  zone_id         = endswith(each.key, "setsunaya.com") ? aws_route53_zone.setsunaya.zone_id : aws_route53_zone.kamutiv.zone_id
  name            = each.value.resource_record_name
  type            = each.value.resource_record_type
  records         = [each.value.resource_record_value]
  ttl             = 300
  allow_overwrite = true # the kamutiv.com validation records already exist
}

resource "aws_acm_certificate_validation" "site" {
  certificate_arn         = aws_acm_certificate.site.arn
  validation_record_fqdns = [for r in aws_route53_record.cert_validation : r.fqdn]
}

# --- Redirect to setsunaya.com ----------------------------------------------
# Runs on every request before the cache. CloudFront allows one function per
# event, so any future viewer-request logic goes into redirect.js.

resource "aws_cloudfront_function" "redirect" {
  name    = "to-setsunaya"
  runtime = "cloudfront-js-2.0"
  comment = "Redirect every other host to https://setsunaya.com"
  publish = true
  code    = file("${path.module}/redirect.js")
}

# --- Guide videos -----------------------------------------------------------
# An iPhone plays a <video> by first asking for two bytes (Range: bytes=0-1)
# and needs 206 Partial Content back with Content-Range; a 200 with the whole
# file makes the player give up (WebKit bug 284443). So /static/video/* gets
# its own behavior that makes sure of Accept-Ranges: bytes and keeps the file at the
# edge (for the max-age=300 that scripts/upload-guide-files.sh sets), so
# CloudFront answers every range itself. Same CORS header as the rest of the
# site (Managed-SimpleCORS).

# Tells browsers to use HTTPS for this domain for a year without asking, so
# not even a first http:// request (which CloudFront only redirects) goes out
# unencrypted. Same CORS header as before (Managed-SimpleCORS).
resource "aws_cloudfront_response_headers_policy" "site" {
  name    = "setsuna-site"
  comment = "SimpleCORS, HTTPS only (HSTS) and no framing by other sites"

  cors_config {
    access_control_allow_credentials = false
    origin_override                  = false

    access_control_allow_headers {
      items = ["*"]
    }
    access_control_allow_methods {
      items = ["GET", "HEAD"]
    }
    access_control_allow_origins {
      items = ["*"]
    }
  }

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = false
      preload                    = false
      override                   = true
    }

    # Only this site may show its pages in a frame (posts embed /map/<id>),
    # so another site can't lay a tool page under its own buttons. The tool
    # pages' own policy (web/tracker/csp.ts) is a <meta> tag, which can't say
    # this; browsers apply both. X-Frame-Options is for older browsers.
    content_security_policy {
      content_security_policy = "frame-ancestors 'self'"
      override                = true
    }
    frame_options {
      frame_option = "SAMEORIGIN"
      override     = true
    }

    # Browsers use each file as the type it's sent as, never a guess.
    content_type_options {
      override = true
    }

    # Other sites see only that a visitor came from setsunaya.com, not from
    # which page. YouTube's player needs at least that much.
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
  }
}

resource "aws_cloudfront_response_headers_policy" "video" {
  name    = "setsuna-video"
  comment = "SimpleCORS plus Accept-Ranges: bytes, for /static/video/*"

  cors_config {
    access_control_allow_credentials = false
    origin_override                  = false

    access_control_allow_headers {
      items = ["*"]
    }
    access_control_allow_methods {
      items = ["GET", "HEAD"]
    }
    access_control_allow_origins {
      items = ["*"]
    }
  }

  custom_headers_config {
    items {
      header   = "Accept-Ranges"
      value    = "bytes"
      override = false
    }
  }
}

# --- The APIs on the site's own domain --------------------------------------
# setsunaya.com/api/<name>/* goes to that API Gateway. Same origin as the
# pages, so browsers skip the permission request (CORS preflight) they send
# before a call to another domain: 4 in 10 requests to the tools' API.
# The gateways' own addresses keep working (Stripe's webhook uses one), and
# which the pages call is set in GitHub (README, "Secrets used by CI").

data "aws_api_gateway_rest_api" "tools" {
  name = "Life Tracker API" # infra/lifegrowth
}

data "aws_apigatewayv2_apis" "http" {
  for_each = { looseleaf = "email-query", billing = "setsuna-billing" } # infra/email-query, infra/billing
  name     = each.value
}

locals {
  apis = merge(
    { tools = { id = data.aws_api_gateway_rest_api.tools.id, stage = "/dev" } },
    { for name, found in data.aws_apigatewayv2_apis.http : name => { id = one(found.ids), stage = "" } },
  )
}

resource "aws_cloudfront_function" "api_path" {
  name    = "setsuna-api-path"
  runtime = "cloudfront-js-2.0"
  comment = "Drop /api/<name> before the request goes to that API"
  publish = true
  code    = file("${path.module}/api-path.js")
}

# --- CloudFront distribution ------------------------------------------------

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  aliases             = local.names
  default_root_object = "index.html"
  http_version        = "http2"
  is_ipv6_enabled     = true
  price_class         = "PriceClass_100"

  # The site's files, from the offline.kamutiv.com bucket (not managed here)
  # over HTTPS. The bucket is in the path because the dots in its name don't
  # fit S3's certificate (*.s3.us-east-1.amazonaws.com covers one label).
  origin {
    origin_id   = "site-files"
    domain_name = "s3.us-east-1.amazonaws.com"
    origin_path = "/offline.kamutiv.com"

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  # A file that isn't there: S3 answers 403 above, so CloudFront asks the
  # bucket's website address, which answers 404 with the site's own error
  # page. (CloudFront's custom error pages would also replace the APIs' 403
  # and 404 answers.) That address has no HTTPS, so it's only for those.
  # 5xx is left out on purpose: trouble with HTTPS must not fall back to HTTP.
  origin_group {
    origin_id = "site"

    failover_criteria {
      status_codes = [403, 404]
    }
    member {
      origin_id = "site-files"
    }
    member {
      origin_id = "offline.kamutiv.com.s3.us-east-1.amazonaws.com"
    }
  }

  # The bucket's website address, for missing pages only (see above).
  origin {
    origin_id   = "offline.kamutiv.com.s3.us-east-1.amazonaws.com"
    domain_name = "offline.kamutiv.com.s3-website-us-east-1.amazonaws.com"

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "http-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  # Leftover from the old EC2/ALB stack; no behavior uses it.
  origin {
    origin_id   = "nlpalb-705537036.us-east-2.elb.amazonaws.com"
    domain_name = "nlpalb-705537036.us-east-2.elb.amazonaws.com"

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  dynamic "origin" {
    for_each = local.apis
    content {
      origin_id   = "api-${origin.key}"
      domain_name = "${origin.value.id}.execute-api.us-east-1.amazonaws.com"
      origin_path = origin.value.stage

      custom_origin_config {
        http_port              = 80
        https_port             = 443
        origin_protocol_policy = "https-only"
        origin_ssl_protocols   = ["TLSv1.2"]
      }
    }
  }

  default_cache_behavior {
    target_origin_id           = "site"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    viewer_protocol_policy     = "redirect-to-https"
    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
    response_headers_policy_id = aws_cloudfront_response_headers_policy.site.id
    default_ttl                = 0
    max_ttl                    = 0
    min_ttl                    = 0

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.redirect.arn
    }
  }

  # The guide videos (see "Guide videos" above). compress is off: a video is
  # already compressed, and byte ranges must count the file as stored.
  ordered_cache_behavior {
    path_pattern               = "/static/video/*"
    target_origin_id           = "site"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = false
    viewer_protocol_policy     = "redirect-to-https"
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" # Managed-CachingOptimized
    response_headers_policy_id = aws_cloudfront_response_headers_policy.video.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.redirect.arn
    }
  }

  # Never cached, and everything but the Host header is passed on (sign-in
  # is the Authorization header). No custom_error_response on this
  # distribution: it would replace the APIs' own 403s, which the pages read.
  dynamic "ordered_cache_behavior" {
    for_each = local.apis
    content {
      path_pattern             = "/api/${ordered_cache_behavior.key}/*"
      target_origin_id         = "api-${ordered_cache_behavior.key}"
      allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cached_methods           = ["GET", "HEAD"]
      compress                 = true
      viewer_protocol_policy   = "https-only"
      cache_policy_id          = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
      origin_request_policy_id = "b689b0a8-53d0-40ab-baf2-68738e2966ac" # Managed-AllViewerExceptHostHeader

      function_association {
        event_type   = "viewer-request"
        function_arn = aws_cloudfront_function.api_path.arn
      }
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.site.certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }
}
