// Shared build step for the life-tracker tool pages (tracker.html,
// analytics.html and the other tools). They are standalone Tailwind pages
// served as-is; the build only injects:
//   <!--NAVBAR-->     the site navbar (these pages don't use Base.astro,
//                     so it's styled with the same Tailwind classes)
//   /tools.css        the Tailwind build for these pages (see toolsCss)
//   {{API_ENDPOINT}}  API Gateway URL, from the API_ENDPOINT env var
//                     (GitHub secret in CI; local default otherwise)
//   footer            the site footer (same columns as Base.astro), with
//                     the privacy link (/privacy#tools), before </body>
//   sign-in           a Google sign-in bar under the navbar, plus
//                     window.authFetch(), which waits for sign-in and sends
//                     the sign-in as a Bearer token: the 30-day session the
//                     API hands back after a Google sign-in, else the Google
//                     ID token. The client ID comes from GOOGLE_CLIENT_ID
//                     (GitHub variable in CI).
//   CSP               a content security policy <meta> (see csp.ts)

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { withContentSecurityPolicy } from './csp';
import { site, commons, personal } from '../data/site';
import { toolByName, guideHref, feedbackHref } from '../data/tools';

// The same places as the site header (Commons, Notebook), plus the Desk, in
// words rather than icons so it reads the same as the rest of the site. The
// bar matches the site header too (#240): warm shade, gold name, dark links
// (the old white-on-tan read at 2.2:1). Desk is marked as the current place,
// since every tool lives on it.
const NAV = [
  { name: commons.name.replace(/^Setsuna /, ''), link: commons.link },
  { name: personal.name, link: personal.link },
  { name: 'Desk', link: '/tools', current: true },
];

function navbar() {
  const links = NAV.map(
    (i) =>
      `<a href="${i.link}" class="flex items-center min-h-11 px-1 min-[346px]:px-[5px] min-[440px]:px-2 sm:px-3 text-[0.9rem] min-[346px]:text-base font-semibold no-underline hover:text-[#8a6500]` +
      (i.current ? ` text-[#8a6500] shadow-[inset_0_-2px_0_#b8860b]" aria-current="true">` : ` text-[#231f1a]">`) +
      `${i.name}</a>`,
  ).join('');
  return (
    `<header class="flex flex-wrap items-center justify-between gap-x-2 sm:gap-x-4 min-h-[60px] px-3 min-[440px]:px-4 sm:px-6 bg-[#f7f0e1] border-b border-[rgba(138,101,0,0.22)]">` +
    `<a href="/" class="text-[1.25rem] min-[440px]:text-[1.4rem] font-bold tracking-[0.02em] text-[#8a6500] no-underline">Setsuna</a>` +
    `<nav class="flex self-stretch" aria-label="Main">${links}</nav></header>`
  );
}

// "Guide": opens the tool's guide (or its entry on /tools until it has one),
// so anyone unsure how a tool works is one tap from the explanation. Only
// for the tools listed in web/data/tools.ts.
const guideLink = (title: string, cls = 'underline text-stone-600 hover:text-stone-900') => {
  const t = toolByName(title);
  return t ? `<a id="auth-guide" href="${guideHref(t)}" class="${cls}">Guide</a>` : '';
};

// "Manage my plan": shown only to someone who pays for a plan, and opens
// /manage for it (drop or swap a tool; Stripe's page for the rest). The
// billing API's /my-plan finds it from their sign-in, so no email is needed.
const planLink = `<a id="auth-plan" href="/manage" class="hidden underline text-stone-600 hover:text-stone-900">Manage my plan</a>`;
const planScript = (billing: string) => `<script>
(() => {
  const BILLING = ${JSON.stringify(billing)};
  let asked = false;
  async function show() {
    const link = document.getElementById('auth-plan');
    if (!link || asked) return;
    if (window.trackerEmail && !window.trackerEmail()) return;   // wait for sign-in
    asked = true;
    try {
      const res = await window.authFetch(BILLING + '/my-plan');
      const data = res.ok ? await res.json() : {};
      if (data.url) { link.href = data.url; link.classList.remove('hidden'); }
      else if (!res.ok) asked = false;   // try again on the next sign-in
    } catch { asked = false; }
  }
  window.addEventListener('load', show);
  window.addEventListener('tracker-signin', show);
})();
</script>`;

// Words for someone who hasn't signed in yet: what the tool is and how to
// get in, not that it's private (the privacy line says what's kept).
const signInText = (title: string) => `Sign in with Google to use ${title}.`;

// Where "Subscribe" goes: the signup page, with this tool picked.
const subscribeHref = (title: string) => {
  const t = toolByName(title);
  return t ? `/subscribe?tool=${t.id}` : '/subscribe';
};

const authBar = (title: string, blurb = '') =>
  `<div id="auth-bar" class="flex flex-wrap items-center justify-end gap-3 px-6 py-2 text-sm text-stone-700 bg-white border-b">` +
  `<span id="auth-status">${signInText(title)}</span>` +
  `<div id="auth-button"></div>` +
  `<a id="auth-request" href="${subscribeHref(title)}" class="hidden underline text-stone-600 hover:text-stone-900">Subscribe</a>` +
  planLink +
  guideLink(title) +
  `<button id="auth-signout" type="button" class="hidden underline text-stone-600 hover:text-stone-900">Sign out</button>` +
  `</div>` +
  // Shown instead of the page content until signed in (see html.signed-out).
  `<div id="auth-gate" class="flex flex-col items-center gap-4 px-6 py-24 text-center text-stone-700">` +
  `<h1 class="text-2xl font-semibold text-stone-900">${title}</h1>` +
  (blurb ? `<p class="max-w-md text-stone-800">${blurb}</p>` : '') +
  `<p id="auth-gate-msg">${signInText(title)}</p>` +
  `<div id="auth-gate-button"></div>` +
  (toolByName(title)
    ? `<p class="text-sm">New here? <a href="${guideHref(toolByName(title)!)}" class="underline">See how ${title} works</a>.</p>`
    : '') +
  `<p class="text-sm">No access yet? <a href="${subscribeHref(title)}" class="underline">Subscribe here</a>.</p>` +
  `<p class="text-xs text-stone-500">What's stored, who can see it and how long it's kept: <a href="/privacy#tools" class="underline">privacy policy</a>` +
  (title === 'Hearty' || title === 'Fitness' ? ` and <a href="/health-privacy" class="underline">health data privacy notice</a>` : '') +
  `.</p>` +
  `</div>`;

// A slim footer for the tool pages: one line, so it never becomes the
// biggest thing on screen while a tool loads (the site's full footer, with
// its columns, stays on the rest of the site). The header already links
// Commons, Notebook and Desk; this keeps the privacy and source links.
const fa = 'inline-flex items-center min-h-6 hover:text-[#8a6500] hover:underline';
function toolFooter(title: string) {
  const t = toolByName(title);
  const year = new Date().getFullYear();
  return (
    `<footer class="mt-12 px-4 py-4 border-t border-[rgba(138,101,0,0.22)] bg-[#f7f0e1] text-sm text-[#5f574c]">` +
    `<div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 max-w-[1200px] mx-auto px-2">` +
    `<p><a href="/" class="font-semibold text-[#8a6500] hover:underline">${site.name}</a> · ${site.tagline}</p>` +
    `<p class="flex flex-wrap gap-x-3.5 gap-y-1">` +
    `<a href="/subscribe" class="${fa}">Subscribe</a>` +
    (t ? `<a href="${feedbackHref(t)}" class="${fa}">Feedback</a>` : '') +
    `<a href="/privacy#tools" class="${fa}">Privacy</a>` +
    // Only the tools that keep health data (Hearty, Fitness) link their notice.
    (title === 'Hearty' || title === 'Fitness' ? `<a href="/health-privacy" class="${fa}">Health data privacy</a>` : '') +
    `<a href="https://github.com/nickumia/world" class="${fa}">Source on GitHub</a>` +
    (site.contactEmail ? `<a href="mailto:${site.contactEmail}" class="${fa}">${site.contactEmail}</a>` : '') +
    `<span>© ${year} nickumia</span></p>` +
    `</div></footer>`
  );
}

// Shown in place of the tool when the API says this account can't use it
// (a 403 with no_access). The API refuses it either way; this only stops the
// page offering forms that can't save. Works the same in the local preview.
// ownerOnly pages (/requests) can't be requested, so they point to /tools.
const noAccessPanel = (title: string, ownerOnly: boolean) =>
  `<div id="no-access" class="flex flex-col items-center gap-4 px-6 py-24 text-center text-stone-700">` +
  `<h1 class="text-2xl font-semibold text-stone-900">${title}</h1>` +
  (ownerOnly
    ? `<p class="max-w-md">This page is only for the site's owner.</p>` +
      `<a href="/tools" class="px-4 py-2 rounded-lg text-white font-medium" style="background:#8a6500">See the tools</a>`
    : `<p class="max-w-md">This account doesn't have access to ${title} yet.</p>` +
      `<a href="${subscribeHref(title)}" class="px-4 py-2 rounded-lg text-white font-medium" style="background:#8a6500">Subscribe</a>` +
      (toolByName(title) ? `<p class="text-sm">Curious first? <a href="${guideHref(toolByName(title)!)}" class="underline">See how ${title} works</a>.</p>` : '') +
      // Shown only when the API says so (access ended, data kept): what they
      // saved here stays theirs to take, or to delete for good.
      `<p id="no-access-export" hidden class="max-w-md text-sm text-stone-600">Used ${title} before? Your data is kept. ` +
      `<button type="button" class="underline hover:text-stone-900" data-file="${title.toLowerCase()}">Download what you saved</button>` +
      `<span id="no-access-delete" hidden> or <button type="button" class="underline hover:text-stone-900">delete it for good</button></span>.` +
      `<span class="block mt-1" role="status"></span></p>`) +
  `</div>`;
// The tool stays hidden (tool-checking) until the API's first answer says
// this account may use it, so someone without access never sees the forms.
// Meanwhile a quiet "Opening <tool>…" line holds its place. A cap of 10 s
// shows it anyway if the API never answers, so the page can say why.
// Someone whose device already holds their own copy of this tool's data
// (localStorage "tool_cache:<page>", for the signed-in email) has used it
// before, so the tool shows at once from that copy while the API warms up.
// With JavaScript off or blocked nothing here can work, so this shows in place
// of the tool and the sign-in bar, not a form that never answers. It shows
// until the page's own script adds html.js (noAccessScript, in <head>), rather
// than through <noscript>, which blockers often leave out or rewrite.
const needsJsPanel = (title: string) => {
  const t = toolByName(title);
  return `<div id="needs-js" class="flex flex-col items-center gap-4 px-6 py-24 text-center text-stone-700">` +
    `<h1 class="text-2xl font-semibold text-stone-900">Please allow JavaScript</h1>` +
    `<p class="max-w-md">${title} needs JavaScript to sign you in and work. Allow it for setsunaya.com and accounts.google.com in your browser or blocker, then reload this page.</p>` +
    (t ? `<p class="text-sm">Curious first? <a href="${guideHref(t)}" class="underline">See how ${title} works</a>.</p>` : '') +
    `</div>`;
};
const loadingPanel = (title: string) =>
  `<p id="tool-loading" class="px-6 py-16 text-center text-stone-500" role="status">Opening ${title}…</p>`;
const noAccessScript = `<style>
  html.js #needs-js { display: none; }
  html:not(.js) #needs-js ~ :not(footer) { display: none !important; }
  html:not(.no-access) #no-access { display: none; }
  html.no-access body > .container, html.tool-checking body > .container { display: none; }
  html:not(.tool-checking) #tool-loading, html.signed-out #tool-loading, html.no-access #tool-loading { display: none; }
  /* While "Opening <tool>…" holds the page, the footer waits too, so the
     page is just the header and that line rather than a footer mid-screen. */
  html.tool-checking:not(.signed-out):not(.no-access) body > footer { display: none; }
</style>
<script>
(() => {
  const root = document.documentElement;
  root.classList.add('js');
  const done = () => root.classList.remove('tool-checking');
  const page = location.pathname.replace(/^\\/+|\\.html$/g, '');
  function hasOwnCopy() {
    try {
      // The sign-in authScript will use: the 30-day session, else this tab's Google token.
      const me = ['setsuna_session', 'tracker_id_token'].map((k) => {
        const t = (k === 'setsuna_session' ? localStorage : sessionStorage).getItem(k);
        const p = t && JSON.parse(atob(t.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
        return p && p.exp * 1000 > Date.now() + 60000 ? String(p.email || '').toLowerCase() : '';
      }).find(Boolean);
      if (!me) return false;
      const c = JSON.parse(localStorage.getItem('tool_cache:' + page) || 'null');
      return !!(me && c && String(c.me || '').toLowerCase() === me);
    } catch { return false; }
  }
  if (!hasOwnCopy()) root.classList.add('tool-checking');
  window.addEventListener('tracker-signin', () => { if (hasOwnCopy()) done(); });
  setTimeout(done, 10000);
  window.toolNoAccess = async (res) => {
    if (res.status === 403) {
      const body = await res.clone().json().catch(() => ({}));
      if (body.no_access) root.classList.add('no-access');
      if (body.can_export) offerExport(res.url, body.can_delete);
    }
    done();
  };
  function offerExport(apiUrl, canDelete) {
    const box = document.getElementById('no-access-export');
    if (!box || !box.hidden) return;
    const btn = box.querySelector('button'), say = box.querySelector('[role=status]');
    const url = new URL(apiUrl);
    url.search = '?export=1';
    box.hidden = false;
    if (canDelete) offerDelete(url.origin + url.pathname, say);
    btn.addEventListener('click', async () => {
      say.textContent = 'One moment…';
      try {
        const res = await window.authFetch(url.toString());
        const data = await res.json();
        if (!res.ok) { say.textContent = data.error || 'Could not download it.'; return; }
        const blob = new Blob([JSON.stringify(data, null, 1)], { type: 'application/json' });
        const a = Object.assign(document.createElement('a'),
          { href: URL.createObjectURL(blob), download: btn.dataset.file + '-' + new Date().toISOString().slice(0, 10) + '.json' });
        a.click();
        URL.revokeObjectURL(a.href);
        say.textContent = '';
      } catch {
        say.textContent = 'Could not reach the server. Try again in a moment.';
      }
    });
  }
  function offerDelete(apiUrl, say) {
    const box = document.getElementById('no-access-delete');
    box.hidden = false;
    box.querySelector('button').addEventListener('click', async () => {
      const typed = prompt('This deletes everything you saved here, for good. Download a copy first if you want one.\\n\\nType "delete" to confirm:');
      if (typed == null) return;
      say.textContent = 'One moment…';
      try {
        const res = await window.authFetch(apiUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'delete_all_data', confirm: typed.trim().toLowerCase() }) });
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
          try { localStorage.removeItem('tool_cache:' + page); } catch {}
          say.parentElement.replaceChildren(say);   // nothing left to download or delete
        }
        say.textContent = res.ok ? 'Everything you saved here was deleted.' : data.error || 'Could not delete it.';
      } catch {
        say.textContent = 'Could not reach the server. Try again in a moment.';
      }
    });
  }
})();
</script>`;

// Kept dependency-free: Google Identity Services gives us an ID token (a JWT,
// valid ~1h) which the lambda verifies. sessionStorage keeps it for this tab.
// Once the API has accepted it, the answer carries a session of its own
// (header X-Setsuna-Session, see "tool session" in infra/lifegrowth/
// lambda_function.py): good for 30 days of use, kept in localStorage so
// every tab and every reopen is signed in without asking Google. The API
// still checks access on every request, so a removed person is refused as
// fast as before, and Sign out here clears it in every tab.
function authScript(clientId: string, title: string) {
  return `<script src="https://accounts.google.com/gsi/client" async></script>
<style>
  html.signed-out body > .container, html.signed-out #auth-bar { display: none; }
  html:not(.signed-out) #auth-gate { display: none; }
</style>
<script>
(() => {
  const CLIENT_ID = ${JSON.stringify(clientId)};
  const SIGN_IN = ${JSON.stringify(signInText(title))};
  const KEY = 'tracker_id_token';     // Google ID token, this tab only (sessionStorage)
  const SESSION = 'setsuna_session';   // the API's 30-day session, every tab (localStorage)
  const HEADER = 'X-Setsuna-Session';
  const SIGNED_OUT = 'setsuna_signed_out';   // written on sign-out, so every open tab signs out too
  const waiting = [];
  let generation = 0;   // bumped on sign-out, so a late answer can't sign back in
  const $ = (id) => document.getElementById(id);

  function claims(token) {
    try {
      const b64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      const p = JSON.parse(atob(b64));
      return p.exp * 1000 > Date.now() + 60000 ? p : null; // treat <1 min left as expired
    } catch { return null; }
  }
  function stored(area, key) { try { const t = area.getItem(key); return t && claims(t) ? t : null; } catch { return null; } }
  function load() { return stored(localStorage, SESSION) || stored(sessionStorage, KEY); }
  function save(t) { try { t ? sessionStorage.setItem(KEY, t) : sessionStorage.removeItem(KEY); } catch {} }
  function saveSession(t) { try { t ? localStorage.setItem(SESSION, t) : localStorage.removeItem(SESSION); } catch {} }
  // Drops a sign-in the API refused, so the next request uses the other or asks Google.
  function forget(t) {
    try {
      if (localStorage.getItem(SESSION) === t) saveSession(null);
      if (sessionStorage.getItem(KEY) === t) save(null);
    } catch {}
  }
  // Keeps the session an answer carries (new after a Google sign-in, or renewed).
  function keepSession(res, gen) {
    const t = res.headers.get(HEADER);
    if (t && gen === generation && claims(t)) saveSession(t);
  }
  window.trackerToken = load;   // for keepalive saves that can't wait on authFetch
  // Runs in <head>, before first paint, so the form never flashes for signed-out visitors.
  document.documentElement.classList.toggle('signed-out', !load());

  function render(message) {
    const t = load(), c = t && claims(t);
    document.documentElement.classList.toggle('signed-out', !c);
    if (!$('auth-status')) return;
    $('auth-status').textContent = message || (c ? 'Signed in as ' + c.email : SIGN_IN);
    $('auth-gate-msg').textContent = message || SIGN_IN;
    $('auth-button').classList.toggle('hidden', !!c);
    $('auth-signout').classList.toggle('hidden', !c);
  }

  // Pages may keep a copy of their data on the device to show at once
  // (localStorage keys starting "tool_cache:", each holding { me, data }).
  // trackerEmail() is who's signed in, so a page shows only its own copy;
  // signing out wipes them all.
  window.trackerEmail = () => { const t = load(), c = t && claims(t); return c ? c.email : null; };
  function clearCaches() {
    try { Object.keys(localStorage).filter((k) => k.startsWith('tool_cache:')).forEach((k) => localStorage.removeItem(k)); } catch {}
  }

  // Ends this tab's sign-in: token, on-device copies, and Google's silent
  // re-sign-in (so the next sign-in is a click). Used by Sign out, and when
  // the API says the account itself was refused (disabled, removed, signed
  // out by the admin), so a removed person's page stops showing their data.
  // fromOtherTab: another tab ended it (SIGNED_OUT below), so don't announce it again.
  function endSession(message, fromOtherTab) {
    generation++;
    save(null);
    saveSession(null);
    if (!fromOtherTab) { try { localStorage.setItem(SIGNED_OUT, String(Date.now())); } catch {} }
    clearCaches();
    if (window.google && google.accounts && google.accounts.id) google.accounts.id.disableAutoSelect();
    render(message);
  }

  function signedIn(t) {
    render();
    window.dispatchEvent(new Event('tracker-signin'));
    waiting.splice(0).forEach((resolve) => resolve(t));
  }
  function onCredential(resp) {
    save(resp.credential);
    signedIn(resp.credential);
  }

  // Another tab signed out, or got a session: follow it.
  window.addEventListener('storage', (e) => {
    if (e.key === SIGNED_OUT && e.newValue) return endSession(undefined, true);
    if (e.key !== SESSION) return;
    const t = load();
    if (t && waiting.length) signedIn(t);
    else render();
  });

  function token() {
    const t = load();
    if (t) return Promise.resolve(t);
    render();
    if (window.google && google.accounts && google.accounts.id) google.accounts.id.prompt();
    return new Promise((resolve) => waiting.push(resolve));
  }

  // Too many requests (429): from the per-person limit (body has retry_after)
  // or API Gateway's shared one (no hint, so back off 1, 2, 4 s). The whole
  // tab pauses, not just that request, so a runaway page slows itself down
  // instead of crowding out everyone else (#196). The request never ran, so
  // sending it again is safe.
  let pausedUntil = 0;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // fetch() that waits for sign-in and attaches it. A 401 that doesn't end
  // the session (expired, or the server's secret changed) drops that sign-in
  // and sends once more after the next one (Google's, silent when it can).
  window.authFetch = async (url, opts = {}) => {
    let res, retried = false;
    for (let attempt = 0; ; attempt++) {
      if (pausedUntil > Date.now()) await sleep(pausedUntil - Date.now());
      const t = await token(), gen = generation;
      res = await fetch(url, { ...opts, headers: { ...(opts.headers || {}), Authorization: 'Bearer ' + t } });
      keepSession(res, gen);
      if (res.status === 401 && !retried) {
        const body = await res.clone().json().catch(() => ({}));
        if (!body.signed_out) { retried = true; forget(t); continue; }
      }
      if (res.status !== 429 || attempt >= 3) break;
      const body = await res.clone().json().catch(() => ({}));
      const secs = Number(body.retry_after) || 2 ** attempt;
      pausedUntil = Math.max(pausedUntil, Date.now() + secs * 1000 + Math.random() * 300);
    }
    if (res.status === 401 || res.status === 403) {
      const body = await res.clone().json().catch(() => ({}));
      if (body.signed_out) endSession(body.error || 'You were signed out.');
      else if (res.status === 401) { save(null); saveSession(null); render('Your sign-in expired. Sign in again, then retry.'); }
      else {
        render('That Google account does not have access to this tool yet.');
        $('auth-request')?.classList.remove('hidden');
      }
    }
    await window.toolNoAccess(res);
    return res;
  };

  window.addEventListener('load', () => {
    $('auth-signout').addEventListener('click', () => endSession());
    if (!CLIENT_ID) { render('Sign-in is not configured (GOOGLE_CLIENT_ID missing at build time).'); return; }
    // Signed in with a session, the tool works without Google's script.
    if (!window.google) { render(load() ? undefined : 'Could not load Google sign-in. Check your connection or blockers.'); return; }
    google.accounts.id.initialize({ client_id: CLIENT_ID, callback: onCredential, auto_select: true, use_fedcm_for_prompt: true });
    google.accounts.id.renderButton($('auth-button'), { theme: 'outline', size: 'medium', text: 'signin_with' });
    google.accounts.id.renderButton($('auth-gate-button'), { theme: 'filled_blue', size: 'large', text: 'signin_with' });
    if (!load()) google.accounts.id.prompt();
    render();
  });
})();
</script>`;
}

// `npm run dev:local` only: no Google sign-in, authFetch is plain fetch
// against scripts/dev-api.py. Needs both `astro dev` and DEV_NO_AUTH=1, so a
// production build can never include it.
const devBar = (title: string) =>
  `<div id="auth-bar" class="flex flex-wrap items-center justify-between gap-3 px-6 py-2 text-sm text-amber-900 bg-amber-50 border-b">` +
  `<span>Local preview: sign-in skipped, data in .dev-data/</span>` +
  `<span class="flex gap-3">` + planLink + guideLink(title, 'underline hover:text-amber-950') + `</span></div>`;
const devScript = `<script>window.authFetch = async (url, opts) => { const res = await fetch(url, opts); await window.toolNoAccess(res); return res; };</script>`;

// blurb: optional one-line description on the sign-in screen (plain text);
// a listed tool falls back to its description in web/data/tools.ts.
// Tailwind for the tool pages is built at deploy time (npm run tools-css ->
// public/tools.css, only the classes these pages use) instead of the Tailwind
// CDN script, so no third-party script runs next to the sign-in token. The
// ?v= hash makes browsers fetch it again when it changes. It goes last in
// <head>, where the CDN put its styles, so the cascade is unchanged.
function toolsCss(): string {
  try {
    const v = createHash('sha1').update(readFileSync(join(process.cwd(), 'public/tools.css'))).digest('hex').slice(0, 10);
    return `<link rel="stylesheet" href="/tools.css?v=${v}">`;
  } catch {
    return '<link rel="stylesheet" href="/tools.css">';
  }
}

// otherApis: endpoints a page calls besides API_ENDPOINT (talks.html.ts
// passes the Passaround API), for the page's content security policy.
// ownerOnly: a page only the owner can use (no "Subscribe" offered).
export function renderTool(raw: string, title: string, blurb = '', otherApis: string[] = [], ownerOnly = false): Response {
  const endpoint = process.env.API_ENDPOINT || 'http://localhost:5000/tracker';
  const clientId = process.env.GOOGLE_CLIENT_ID || '';
  const dev = import.meta.env.DEV && process.env.DEV_NO_AUTH === '1';
  const billing = process.env.BILLING_ENDPOINT || '';
  const intro = blurb || toolByName(title)?.description || '';
  const html = raw
    .replace('<!--NAVBAR-->', navbar() + needsJsPanel(title) + (dev ? devBar(title) : authBar(title, intro)) + noAccessPanel(title, ownerOnly) + loadingPanel(title))
    .replace('</head>', noAccessScript + '\n' + (dev ? devScript : authScript(clientId, title)) + '\n' + (billing ? planScript(billing) + '\n' : '') + toolsCss() + '\n</head>')
    .replace('</body>', toolFooter(title) + '\n</body>')
    .replaceAll('{{API_ENDPOINT}}', endpoint);
  const apis = [...new Set([endpoint, ...otherApis, ...(billing ? [billing] : [])])];
  return new Response(withContentSecurityPolicy(html, apis), {
    headers: { 'Content-Type': 'text/html; charset=utf-8' },
  });
}
