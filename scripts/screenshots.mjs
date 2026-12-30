#!/usr/bin/env node
// Takes the pictures the tool guides use, from sample data, so they never
// need taking by hand: `npm run screenshots`. It starts the local preview
// (scripts/dev-api.py and astro dev, on their own ports, with a throwaway data
// folder filled from scripts/screenshots/fixtures.mjs), opens each scene in
// scripts/screenshots/scenes.mjs in a headless browser, and saves the
// pictures under build/screenshots/guides/ (on main, GitHub uploads them to
// the site's /static/img/guides/; they stay out of the repo). The browser's clock is pinned to
// the sample data's date, so nothing changes between runs unless the pages
// do. The pages load as https://setsunaya.com (answered from the local
// servers, never the real site), so links and QR codes read as they will for
// people; anything else outside but the site's Google Fonts is refused,
// analytics included. GitHub runs this on pull requests that touch the tools or the guides
// (.github/workflows/guides.yml).
//
//   npm run screenshots                  every scene
//   npm run screenshots -- checklist     one tool's scenes
//   node scripts/screenshots.mjs --frames checklist
//                                        the stills for that tool's guide video
//                                        (videoFrames in scenes.mjs), into
//                                        build/video/frames/ for scripts/videos.mjs
//   node scripts/screenshots.mjs --frames --portrait checklist
//                                        the same, upright (900x1350), into
//                                        build/video/frames-portrait/ for the short
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer';
import { NOW, writeFixtures } from './screenshots/fixtures.mjs';
import { scenes, videoFrames } from './screenshots/scenes.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const API_PORT = 5055, SITE_PORT = Number(process.env.SHOTS_PORT) || 4399;   // SHOTS_PORT: when 4399 is taken
const LOCAL_SITE = `http://localhost:${SITE_PORT}`, LOCAL_API = `http://localhost:${API_PORT}`;
const SITE = 'https://setsunaya.com', API = SITE + '/__api';
const args = process.argv.slice(2);
const FRAMES = args.includes('--frames');
// --portrait: the same stills, upright, for the short vertical videos.
const PORTRAIT = args.includes('--portrait');
const OUT = join(ROOT, FRAMES ? `build/video/frames${PORTRAIT ? '-portrait' : ''}` : 'build/screenshots/guides');
const SIZES = {
  video: PORTRAIT ? { width: 420, height: 630, deviceScaleFactor: 1350 / 630, isMobile: true, hasTouch: true }
    : { width: 960, height: 540, deviceScaleFactor: 2 },
  desktop: { width: 1280, height: 860, deviceScaleFactor: 1 },
  phone: { width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
};
const only = args.filter((a) => !a.startsWith('--'));
const wanted = (FRAMES ? videoFrames : scenes).filter((s) => !only.length || only.includes(s.tool) || only.includes(`${s.tool}/${s.name}`));
if (!wanted.length) { console.error(`No scenes match ${only.join(' ')}`); process.exit(1); }

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(url, what, seconds = 120) {
  for (let i = 0; i < seconds * 2; i++) {
    try { if ((await fetch(url)).status < 500) return; } catch {}
    await sleep(500);
  }
  throw new Error(`${what} did not start (${url})`);
}

// The browser's clock: NOW when the page opens, then running on as usual.
const pinClock = (start) => {
  const shift = start - Date.now(), Real = Date;
  class Pinned extends Real {
    constructor(...a) { if (a.length) super(...a); else super(Real.now() + shift); }
    static now() { return Real.now() + shift; }
  }
  globalThis.Date = Pinned;
};
// Pictures show a signed-in person, not the local-preview notice; and no
// caret blinking or animations mid-frame.
const tidy = () => {
  // astro dev's live-reload socket can't reach setsunaya.com; left to retry,
  // it would reload the page mid-picture.
  const Real = window.WebSocket;
  window.WebSocket = function (url, p) {
    if (new URL(String(url), location.href).hostname === 'setsunaya.com') return Object.assign(new EventTarget(), { readyState: 0, send() {}, close() {} });
    return new Real(url, p);
  };
  const go = () => {
    const note = document.querySelector('#auth-bar > span:first-child');
    if (note) note.textContent = 'Signed in as mia@setsunaya.com';
    if (document.getElementById('shot-tidy')) return;
    const st = document.createElement('style');
    st.id = 'shot-tidy';
    st.textContent = '*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';
    document.head.append(st);
  };
  document.addEventListener('DOMContentLoaded', go);
};

// https://setsunaya.com/... comes from astro dev, /__api/... from dev-api.py.
// The site's Google Fonts load as they do for people. Everything else stays
// offline (analytics included).
const FONTS = ['https://fonts.googleapis.com/', 'https://fonts.gstatic.com/'];
const DROP = new Set(['content-encoding', 'content-length', 'transfer-encoding', 'connection']);
async function answer(req) {
  const url = req.url();
  if (!url.startsWith(SITE + '/')) {
    const ok = url.startsWith('data:') || url.startsWith('blob:') || FONTS.some((f) => url.startsWith(f));
    return ok ? req.continue() : req.abort();
  }
  const path = url.slice(SITE.length);
  const to = path.startsWith('/__api/') || path.startsWith('/__api?') ? LOCAL_API + path.slice(6) : LOCAL_SITE + path;
  const headers = { ...req.headers() };
  delete headers.host;
  const res = await fetch(to, { method: req.method(), headers, body: req.postData(), redirect: 'manual' });
  const out = {};
  res.headers.forEach((v, k) => { if (!DROP.has(k)) out[k] = v; });
  if (out.location) out.location = out.location.replace(LOCAL_SITE, SITE);
  await req.respond({ status: res.status, headers: out, body: Buffer.from(await res.arrayBuffer()) });
}

const data = mkdtempSync(join(tmpdir(), 'setsuna-shots-'));
writeFixtures(data);
const kids = [];
let browser;
function stop() {
  browser?.close().catch(() => {});
  for (const k of kids) { try { process.kill(-k.pid); } catch { try { k.kill(); } catch {} } }
  rmSync(data, { recursive: true, force: true });
}
process.on('SIGINT', () => { stop(); process.exit(130); });

try {
  if (!existsSync(join(ROOT, 'build/nutrition_knowledge.json'))) spawnSync('npm', ['run', 'nutrition'], { cwd: ROOT, stdio: 'inherit' });
  spawnSync('npm', ['run', 'tools-css'], { cwd: ROOT, stdio: 'inherit' });
  const start = (cmd, args, env = {}) => {
    const k = spawn(cmd, args, { cwd: ROOT, env: { ...process.env, ...env }, detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
    const log = [];
    k.stdout.on('data', (b) => log.push(b)); k.stderr.on('data', (b) => log.push(b));
    k.log = () => Buffer.concat(log).toString();
    kids.push(k);
    return k;
  };
  const api = start('python3', ['scripts/dev-api.py', '--port', String(API_PORT), '--data', data, '--now', NOW]);
  const site = start('npx', ['astro', 'dev', '--port', String(SITE_PORT), '--ignore-lock'], {
    API_ENDPOINT: `${API}/tracker`, EMAIL_QUERY_ENDPOINT: API,
    BILLING_ENDPOINT: '', DEV_NO_AUTH: '1', ASTRO_TELEMETRY_DISABLED: '1',
  });
  try {
    await waitFor(`${LOCAL_API}/talks`, 'The local API');
    await waitFor(`${LOCAL_SITE}/checklist`, 'astro dev');
  } catch (e) {
    console.error(api.log(), site.log());
    throw e;
  }

  // A proxy the machine needs (HTTPS_PROXY) has to stay reachable too.
  const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
  const reachable = ['localhost', 'fonts.googleapis.com', 'fonts.gstatic.com', ...(proxy ? [new URL(proxy).hostname] : [])];
  // Anything the interception below misses (the browser's own background
  // fetches) goes nowhere instead of to the real site.
  browser = await puppeteer.launch({ args: ['--no-sandbox', '--lang=en-US', '--font-render-hinting=none',
    `--host-resolver-rules=MAP * ~NOTFOUND, ${reachable.map((h) => `EXCLUDE ${h}`).join(', ')}`] });
  const start0 = Date.parse(NOW);
  for (const s of wanted) {
    const page = await browser.newPage();
    await page.emulateTimezone('America/New_York');
    await page.setExtraHTTPHeaders({ 'Accept-Language': 'en-US' });
    await page.setViewport(SIZES[s.size]);
    await page.evaluateOnNewDocument(pinClock, start0);
    await page.evaluateOnNewDocument(tidy);
    await page.setRequestInterception(true);
    page.on('request', (req) => answer(req).catch((e) => { console.error(`  ${req.url()}: ${e.message}`); req.abort().catch(() => {}); }));
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(SITE + s.path, { waitUntil: 'networkidle0' });
    try {
      await s.setup(page);
    } catch (e) {
      throw new Error(`${s.tool}/${s.name}: ${e.message}${errors.length ? '\n  page errors: ' + errors.join('\n  ') : ''}`);
    }
    await page.evaluate(() => document.fonts.ready);
    await sleep(300);
    mkdirSync(join(OUT, s.tool), { recursive: true });
    const file = join(OUT, s.tool, `${s.name}.png`);
    const target = s.clip ? await page.$(s.clip) : page;
    const shot = await target.screenshot({ type: 'png', ...(s.fullPage && !s.clip ? { fullPage: true } : {}) });
    const old = existsSync(file) ? readFileSync(file) : null;
    if (!old || !old.equals(shot)) writeFileSync(file, shot);
    console.log(`${old && old.equals(shot) ? 'same   ' : 'updated'} ${s.tool}/${s.name}.png${s.note ? '  ' + s.note : ''}`);
    await page.close();
  }
} finally {
  stop();
}
