# Setsuna domain migration guide — kamutiv.com → setsunaya.com

Dec 8, 2026 · @nickumia

## Overview

setsunaya.com becomes the site's address, and kamutiv.com sends visitors there with a permanent (301) redirect. All of it is managed in a new Terraform stack, `infra/site`, in the `nickumia/world` repo. The work is five phases, each its own pull request. Until Phase 5, any phase can be undone.

| Piece | What happens |
| --- | --- |
| kamutiv.com hosted zone | Imported. Kept until Phase 5. |
| setsunaya.com hosted zone | Route 53 created it when the domain was registered. Imported. |
| Domain registrations (both) | Kept out of Terraform, because a plan would print the registrant contacts into the public Actions logs. Auto-renew and the transfer lock are set in the Route 53 console. |
| ACM certificate (us-east-1) | Replaced by one certificate for setsunaya.com, www.setsunaya.com, kamutiv.com, www.kamutiv.com and offline.kamutiv.com. |
| CloudFront distribution | Imported. Gains the setsunaya.com names and a redirect function. |
| offline.kamutiv.com hostname | A live name on the distribution, with its own A record. It redirects like kamutiv.com and is retired with it in Phase 5. |
| S3 bucket `offline.kamutiv.com` | Untouched and left outside Terraform. A bucket can't be renamed, and CloudFront reaches it at its Amazon address, so the name doesn't matter. |
| `kamutiv-life-tracker-data` bucket, TFC org `kamutiv`, utterances comments | Unchanged. |
| Brand text on the site | "Kamutiv Tech" becomes "Setsuna". |

1. **Adopt.** Import what exists. The first plan must show zero changes.
2. **Add setsunaya.com.** The site answers on both domains.
3. **Switch.** setsunaya.com becomes the main address, kamutiv.com redirects to it, and the site text is renamed.
4. **Outside the repo.** Google sign-in, Search Console, and links elsewhere.
5. **Retire kamutiv.com** before it expires.

## Status

As of 2026-12-09, Phases 1–3 are live and Phase 4 is done except for the Search Console change of address and the external links.

| Phase | Status | Notes |
| --- | --- | --- |
| 1 — Adopt | Done | PR #182 imported 6 resources with no changes: both hosted zones, the kamutiv.com and offline.kamutiv.com A records, the certificate and the distribution. |
| 2 — Add setsunaya.com | Done | New certificate. setsunaya.com A/AAAA records and the missing www.kamutiv.com records were added. The distribution was updated in place. |
| 3 — Switch | Done | Redirect shipped as 302, verified, then switched to 301. Site renamed to Setsuna. email-query CORS allows setsunaya.com. |
| 4 — Outside the repo | Mostly done | Open: Search Console change of address, and external links. |
| 5 — Retire kamutiv.com | Planned | Renew once at the 2027-03-08 expiry, then retire in early 2028. |

A separate known issue, which predates the migration: pages whose address ends in a slash, such as `/talks/`, return 404 on both domains.

## Before you start

These four steps are done by hand. Nothing in the repo changes until they're finished.

- [x] **Register setsunaya.com in Route 53**, with auto-renew, the transfer lock and privacy protection on. Route 53 creates the hosted zone.
- [x] **Create the Terraform Cloud workspace** in the `kamutiv` org. It's `world-domains`. The code lives in `infra/site`, whose `versions.tf` names that workspace. Give it AWS credentials as sensitive environment variables, with Route 53, ACM and CloudFront permissions.
- [x] **Put the existing IDs in the workspace as Terraform variables**, not in code.
- [x] **Check the distribution for an existing viewer-request function.** CloudFront allows only one per event, so any existing one would need the redirect merged into it.

| Variable | Where to find it |
| --- | --- |
| `kamutiv_zone_id` | Route 53 → Hosted zones → kamutiv.com |
| `setsunaya_zone_id` | Route 53 → Hosted zones → setsunaya.com |
| `distribution_id` | CloudFront → Distributions (starts with E) |
| `certificate_arn` | ACM, region us-east-1 → the kamutiv.com certificate (mark it sensitive) |

**CI and the public logs.** The repo's GitHub Actions logs are public, and import plans print ARNs that contain the AWS account ID. CI masks the account ID using an `AWS_ACCOUNT_ID` repository secret, and `certificate_arn` is marked sensitive. A newer push to a pull request cancels that PR's older plans. Applies run in their own queue and are never cancelled.

## Phase 1 — Adopt the existing setup

This phase brings what exists today under Terraform without changing anything. It's done when the plan says **N to import, 0 to add, 0 to change, 0 to destroy**.

**Files** in `infra/site/`:

- `versions.tf`: copied from `infra/email-query`. It points at workspace `world-domains`, uses only the `aws` provider, and sets `region = "us-east-1"` (where CloudFront certificates live). It has **no `default_tags` yet**: tags would show up as changes and spoil the zero-change plan. They're added in Phase 2.
- `variables.tf`: the four variables from *Before you start*, with `certificate_arn` marked `sensitive = true`.
- `imports.tf`: one import block per resource, with every ID taken from a variable.
- `main.tf`: the resource definitions, generated in step 2 below.

```hcl
# imports.tf
# Domain registrations stay out of Terraform: a plan would print the
# registrant contacts into the public Actions logs.
import {
  to = aws_route53_zone.kamutiv
  id = var.kamutiv_zone_id
}
import {
  to = aws_route53_zone.setsunaya
  id = var.setsunaya_zone_id
}
import {
  to = aws_acm_certificate.site
  id = var.certificate_arn
}
import {
  to = aws_cloudfront_distribution.site
  id = var.distribution_id
}
# The two existing records that point at CloudFront.
# Record IDs are <zone id>_<name>_<type>.
import {
  to = aws_route53_record.kamutiv["kamutiv.com_A"]
  id = "${var.kamutiv_zone_id}_kamutiv.com_A"
}
import {
  to = aws_route53_record.kamutiv["offline.kamutiv.com_A"]
  id = "${var.kamutiv_zone_id}_offline.kamutiv.com_A"
}
```

**Steps:**

1. Write `versions.tf`, `variables.tf` and `imports.tf`.
2. Generate the resource code on your machine. A plan that generates config never writes state, so this is safe to run.
   1. In a scratch copy of the folder, comment out the `cloud { … }` block.
   2. Put the four variable values in a `scratch.auto.tfvars`, and never commit that file.
   3. Config generation can't target a `for_each` key. For this step only, point the record imports at plain names, for example `aws_route53_record.kamutiv_apex`.
   4. Run `terraform init`, then `terraform plan -generate-config-out=generated.tf`.
3. Copy the generated resources into `main.tf` and tidy them up:
   - Merge the records into the keyed `aws_route53_record.kamutiv` map by hand, and change the import blocks back to the keyed addresses.
   - Replace literal IDs with references, for example `zone_id = aws_route53_zone.kamutiv.zone_id`.
   - Delete any line holding an account ID or ARN that isn't needed.
4. Open a pull request. The speculative plan in Actions must show imports only. If it shows a change, adjust `main.tf` until it doesn't.
5. Merge. The apply records the resources in the workspace's state, and AWS doesn't change.

Once a resource is imported, deleting its code makes Terraform destroy the real thing. To stop managing something, use a `removed` block with `destroy = false`. *Checks and rollback* below shows how.

## Phase 2 — Add setsunaya.com

After this pull request, the same site answers on both domains and nothing redirects yet. It's done when `https://setsunaya.com` and `https://kamutiv.com` both load the site.

Changing a certificate's names forces AWS to replace it. `create_before_destroy` means the new certificate is issued and validated, CloudFront switches to it, and only then is the old one deleted.

```hcl
locals {
  primary = "setsunaya.com"
  # offline.kamutiv.com is a live name on the distribution; it stays until Phase 5.
  names = [
    "setsunaya.com", "www.setsunaya.com",
    "kamutiv.com", "www.kamutiv.com", "offline.kamutiv.com",
  ]
}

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
  allow_overwrite = true # kamutiv.com's validation record already exists
}

resource "aws_acm_certificate_validation" "site" {
  certificate_arn         = aws_acm_certificate.site.arn
  validation_record_fqdns = [for r in aws_route53_record.cert_validation : r.fqdn]
}

# setsunaya.com and www.setsunaya.com point at the distribution.
resource "aws_route53_record" "setsunaya" {
  for_each = {
    for p in setproduct(["setsunaya.com", "www.setsunaya.com"], ["A", "AAAA"]) : "${p[0]}_${p[1]}" => p
  }
  zone_id = aws_route53_zone.setsunaya.zone_id
  name    = each.value[0]
  type    = each.value[1]
  alias {
    name                   = aws_cloudfront_distribution.site.domain_name
    zone_id                = aws_cloudfront_distribution.site.hosted_zone_id
    evaluate_target_health = false
  }
}

# www.kamutiv.com had no DNS record before the migration; it gets the same
# alias records, in the kamutiv.com zone.
```

In the distribution, which was imported in Phase 1:

```hcl
aliases = local.names

viewer_certificate {
  acm_certificate_arn      = aws_acm_certificate_validation.site.certificate_arn
  ssl_support_method       = "sni-only"
  minimum_protocol_version = "TLSv1.2_2021"
}
```

- **Default tags arrive here.** Add `default_tags` to the provider in this pull request. The plan then shows tag updates on the imported resources, which is expected.
- Drop the `AAAA` records if the distribution has IPv6 turned off (`is_ipv6_enabled = false`).
- The plan should show: a new certificate and its validation records, the setsunaya.com and www.kamutiv.com records, tag updates, and an in-place update to the distribution. If it shows the distribution being replaced, stop and check before merging.
- The apply waits for ACM to validate the certificate. That usually takes a few minutes.

## Phase 3 — Make setsunaya.com the main address

This pull request makes every hostname other than `setsunaya.com` redirect there, keeping the page and query string, and renames the site to Setsuna. It's done when `https://kamutiv.com/talk?t=x` redirects to `https://setsunaya.com/talk?t=x`.

**The redirect** is a CloudFront Function that runs on every request before the cache:

```javascript
// infra/site/redirect.js
function handler(event) {
  var request = event.request;
  var host = request.headers.host ? request.headers.host.value : '';
  if (host === 'setsunaya.com') {
    return request;
  }
  var parts = [];
  for (var key in request.querystring) {
    var item = request.querystring[key];
    var values = item.multiValue ? item.multiValue : [item];
    for (var i = 0; i < values.length; i++) {
      parts.push(key + (values[i].value ? '=' + values[i].value : ''));
    }
  }
  var location = 'https://setsunaya.com' + request.uri + (parts.length ? '?' + parts.join('&') : '');
  return {
    statusCode: 302, // switch to 301 once it's verified
    statusDescription: 'Found',
    headers: { location: { value: location } }
  };
}
```

```hcl
resource "aws_cloudfront_function" "redirect" {
  name    = "to-setsunaya"
  runtime = "cloudfront-js-2.0"
  publish = true
  code    = file("${path.module}/redirect.js")
}

# Inside the distribution's default_cache_behavior, and in any
# ordered_cache_behavior blocks:
function_association {
  event_type   = "viewer-request"
  function_arn = aws_cloudfront_function.redirect.arn
}
```

- **Shipped as 302, then switched to 301.** Browsers remember a 301 indefinitely, so a mistake in it is hard to take back. Ship 302, test with the checks below, then send a one-line pull request changing it to `301` / `Moved Permanently`. Search Console's change of address needs the 301.
- **If a function already exists** (see *Before you start*), keep its logic and put the host check at the top. Return the redirect early, otherwise carry on with the existing code.
- The same function also sends www.setsunaya.com to the bare domain, so there's one address for search engines.

**The rename.** These changes go in the same pull request, so the redirect and the new name arrive together. The `update_offline` deploy runs on merge.

| File | Change |
| --- | --- |
| `astro.config.mjs` | `site: 'https://setsunaya.com'` (canonical URLs and sitemap) |
| `web/layouts/Base.astro` | Title suffix `Kamutiv Tech` → `Setsuna` (line 44 and the comment on line 16). Footer `Kamutiv Technologies™` → `Setsuna` (line 75). |
| `web/components/Navbar.astro` | App bar title (line 13) |
| `web/tracker/render.ts` | Header link text (line 29) |
| `web/pages/talk.astro` | `document.title` suffix (line 52) and the URL in the comment (line 2) |
| `infra/email-query/variables.tf` | Add `https://setsunaya.com` to `cors_origins`. Keep the kamutiv entries until Phase 5. |
| `content/data/resume.json` | Company `Setsuna`, link `https://setsunaya.com/` |
| `README.md`, `infra/email-query/README.md`, `infra/lifegrowth/README_TRACKER.md` | Domain and name references |
| `package.json`, `package-lock.json` | `kamutiv-site` → `setsuna-site` (optional, cosmetic) |

Leave these as they are: the bucket names in `scripts/deploy.sh`, `scripts/seed-checklist.py`, `update_offline.yml` and `infra/lifegrowth`; the TFC org name `kamutiv`; and the `kamutiv.com timeline` column in `one-year-later.csv`, which is historical data. The footer reads "Setsuna" and the year, with no ™. Whether to add © or ™ is tracked in issue #183.

## Phase 4 — Outside the repo

These steps happen in other services. The first one has to be done before Phase 3 merges, or Google sign-in on the tracker breaks.

- [x] **Google sign-in.** `https://setsunaya.com` is added to the OAuth client's *Authorized JavaScript origins*. kamutiv.com stays there until Phase 5.
- [x] **Search Console: add the new site.** setsunaya.com is a *Domain* property, and its verification TXT record is in Terraform in the setsunaya zone.
- [ ] **Search Console: change of address.** Open the kamutiv.com property, go to Settings, then Change of address, and choose setsunaya.com. It checks the 301s before accepting.
- [x] **Checks on setsunaya.com.** Tracker sign-in, talk sign-up and utterances comments all work.
- [ ] **Links you control.** Update your résumé PDF, GitHub profile, YouTube @nickumia channel and video descriptions, social bios and email signature.

## Phase 5 — Retire kamutiv.com

kamutiv.com expires on **2027-03-08** (registry record, checked 2026-12-08), and auto-renew is on. Google asks for redirects to stay up at least 180 days after a change of address, and March 2027 is only about three months away. Decision: renew once more (about $15) and retire it in early 2028.

Merge this pull request **at least a month before the 2028 expiry**:

1. **Certificate.** Remove `kamutiv.com`, `www.kamutiv.com` and `offline.kamutiv.com` from `local.names`. Do this first: ACM renews a certificate only if every name on it still validates, so a lapsed domain would take setsunaya.com's HTTPS down with it.
2. **Distribution.** The aliases follow `local.names`, so they update by themselves. Keep the redirect function, because it still sends www.setsunaya.com to the bare domain.
3. **Registration.** In the Route 53 console, open Registered domains, choose kamutiv.com, and turn off auto-renew. Do this after the March 2027 renewal has gone through. The registration isn't in Terraform, so this step is manual.
4. **kamutiv.com zone.** Set `force_destroy = true` and apply, because the zone still has records Terraform doesn't manage, such as the old Google verification TXT. Then delete the zone resource, its records (kamutiv.com, www and offline) and their import blocks, and apply again.
5. **Origins.** Remove the kamutiv entries from `cors_origins` and from the Google OAuth client.

After the domain lapses it goes through roughly 30–75 days of grace and redemption periods. After that anyone can register it, and old links will lead wherever the new owner points them.

## Checks and rollback

Run these checks after each merge. A phase counts as finished only when every check for it passes.

| After | Run | Expect |
| --- | --- | --- |
| Phase 1 | The plan in the pull request | Imports only: 0 to add, 0 to change, 0 to destroy |
| Phase 2 | `curl -sI https://setsunaya.com` | `HTTP/2 200` |
| Phase 2 | `curl -sI https://kamutiv.com` | `HTTP/2 200` (still served, not redirected yet) |
| Phase 3 | `curl -sI "https://kamutiv.com/talk?t=x"` | `301`, `location: https://setsunaya.com/talk?t=x` |
| Phase 3 | `curl -sI https://offline.kamutiv.com/` | `301` to `https://setsunaya.com/` |
| Phase 3 | `curl -sI https://www.setsunaya.com/` | `301` to `https://setsunaya.com/` |
| Phase 3 | Tracker sign-in and a talk sign-up | Both work on setsunaya.com |
| Phase 5 | `curl -sI https://setsunaya.com` | Still `200` on the new certificate |

**Rolling back:**

- **Phases 2 and 3:** revert the pull request. Terraform puts back the previous aliases, certificate and behaviour. If a 301 was already live, browsers that visited may keep redirecting until their cache clears. That's why Phase 3 starts with 302.
- **Phase 1:** to stop managing a resource without touching it in AWS, replace its code with a `removed` block. Deleting the code alone makes Terraform destroy the resource.

```hcl
removed {
  from = aws_cloudfront_distribution.site
  lifecycle {
    destroy = false
  }
}
```
