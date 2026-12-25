// Content security policy for the tool pages, delivered as a <meta> tag
// because the site is static files on S3 + CloudFront (no response headers
// per page). It allows:
//   scripts  this site, the exact external script URLs a page loads, and
//            each inline <script> by its sha256 hash (computed from the
//            final HTML, so the injected sign-in script and API config are
//            covered). Inline on* attributes are not allowed.
//   fetches  this site, the tool APIs passed in, and Google sign-in
//   frames   Google sign-in's button and prompt only
// Google sign-in's own CSP needs:
// https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid#content_security_policy
// A <meta> policy can't set frame-ancestors; CloudFront sends that one as a
// header, for every page (infra/site/main.tf).
import { createHash } from 'node:crypto';

const GSI = 'https://accounts.google.com/gsi/';

// The browser ends a script at the first </script followed by whitespace, /
// or >, and an end tag may carry junk up to its >, so a lazy match is exact.
const SCRIPT = /<script\b([^>]*)>([\s\S]*?)<\/script(?:[\s/][^>]*)?>/gi;
const SRC = /\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')/i;

function webOrigin(url: string): string | null {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.origin : null;
  } catch {
    return null;
  }
}

function isExternal(url: string): boolean {
  return /^https?:\/\//i.test(url);
}

export function scriptSources(html: string): { urls: string[]; hashes: string[] } {
  const urls = new Set<string>();
  const hashes = new Set<string>();
  for (const [, attrs, body] of html.matchAll(SCRIPT)) {
    const src = SRC.exec(attrs);
    if (src) {
      const url = src[1] ?? src[2];
      // Same-site scripts are covered by 'self'; external ones are allowed by
      // exact URL so a different file on the same CDN can't run.
      if (isExternal(url)) urls.add(url.split(/[?#]/)[0]);
    } else {
      hashes.add(`'sha256-${createHash('sha256').update(body, 'utf8').digest('base64')}'`);
    }
  }
  return { urls: [...urls], hashes: [...hashes] };
}

export function contentSecurityPolicy(html: string, apiEndpoints: string[]): string {
  const { urls, hashes } = scriptSources(html);
  const apis = [...new Set(apiEndpoints.map(webOrigin).filter((o): o is string => !!o))];
  return [
    `default-src 'self'`,
    ['script-src', `'self'`, ...urls, ...hashes].join(' '),
    `style-src 'self' 'unsafe-inline' ${GSI}style`,
    ['connect-src', `'self'`, ...apis, GSI].join(' '),
    `frame-src ${GSI}`,
    `img-src 'self' data:`,
    `font-src 'self'`,
    `object-src 'none'`,
    `base-uri 'none'`,
    `form-action 'self'`,
  ].join('; ');
}

// Puts the policy right after <meta charset> (which must stay in the first
// 1024 bytes), ahead of every script in <head>.
export function withContentSecurityPolicy(html: string, apiEndpoints: string[]): string {
  const csp = contentSecurityPolicy(html, apiEndpoints).replace(/"/g, '&quot;');
  const tag = `<meta http-equiv="Content-Security-Policy" content="${csp}">`;
  const charset = /<meta\s+charset=[^>]*>/i;
  if (charset.test(html)) return html.replace(charset, (m) => `${m}\n    ${tag}`);
  return html.replace(/<head(\s[^>]*)?>/i, (m) => `${m}\n${tag}`);
}
