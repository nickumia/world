#!/usr/bin/env node
// Uses the Reach page the way a person would, in a headless browser against
// the real lambda code (scripts/dev-api.py): adds made-up downloads
// (samples.mjs), checks the numbers it shows against the known right answers,
// makes a choice, moves to a second device, and saves pictures.
//
//   node scripts/reach/page-check.mjs [folder for pictures]   (default: build/reach-check)
//
// Needs `npm run tools-css` first. Nothing here touches AWS or Google.
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync, readFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer';
import * as S from './samples.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '../..'), OUT = process.argv[2] || join(ROOT, 'build/reach-check');
const API = 5066, SITE = 4366, PAGE = `http://localhost:${SITE}/reach.html`, DATA = mkdtempSync(join(tmpdir(), 'reach-'));
mkdirSync(OUT, { recursive: true });
const run = (cmd, args, env = {}) => spawn(cmd, args, { cwd: ROOT, env: { ...process.env, ...env }, stdio: 'ignore', detached: true });
const servers = [run('python3', ['scripts/dev-api.py', '--port', API, '--data', DATA], { PERSON_BURST: '1000' }),   // faster than a person
    run('npx', ['astro', 'dev', '--port', SITE], { API_ENDPOINT: `http://localhost:${API}/tracker`, DEV_NO_AUTH: '1', ASTRO_TELEMETRY_DISABLED: '1', CI: '1' })];
const up = async (url) => { for (let i = 0; i < 180; i++) { try { if ((await fetch(url)).status < 500) return; } catch { /* not yet */ } await new Promise((r) => setTimeout(r, 500)); } throw new Error(`${url} did not start`); };

let failed = 0;
const check = (what, got, want) => { const ok = JSON.stringify(got) === JSON.stringify(want); if (!ok) failed++; console.log(`${ok ? 'ok    ' : 'WRONG '} ${what}${ok ? '' : `: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`); };
const saved = () => JSON.parse(readFileSync(join(DATA, 'users/dev/reach.json'), 'utf8'));
const totals = (src) => Object.values(src.days).reduce((n, row) => n + row.reduce((a, v, i) => a + (i % 2 ? v : 0), 0), 0);

const browser = await puppeteer.launch({ args: ['--no-sandbox'], ...(existsSync('/usr/bin/google-chrome') ? { executablePath: '/usr/bin/google-chrome' } : {}) });
try {
    await Promise.all([up(`http://localhost:${API}/reach`), up(PAGE)]);
    const errors = [];
    const device = async (now = '2026-12-21T12:00:00') => {
        const page = await (await browser.createBrowserContext()).newPage();
        await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
        page.on('pageerror', (e) => errors.push(e.message));
        page.on('console', (m) => { if (m.type() === 'error' && !/favicon|404|WebSocket|vite/i.test(m.text())) errors.push(m.text()); });
        page.on('dialog', (d) => d.accept());
        await page.evaluateOnNewDocument((start) => { const Real = Date, shift = new Real(start) - Real.now(); globalThis.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + shift); } static now() { return Real.now() + shift; } }; }, now);
        await page.goto(PAGE, { waitUntil: 'load' });
        await page.waitForFunction(() => !document.documentElement.classList.contains('tool-checking'), { timeout: 30000 });
        return page;
    };
    const text = (page, id) => page.$eval('#' + id, (e) => e.textContent.trim());
    const press = (page, sel) => page.$eval(sel, (e) => e.click());
    const shot = async (page, name, sel) => { const el = sel && (await page.$(sel)); await (el || page).screenshot({ path: join(OUT, name + '.png'), ...(el ? {} : { fullPage: true }) }); };
    const add = async (page, site, files) => {
        const dir = mkdtempSync(join(tmpdir(), 'reach-in-')), paths = Object.entries(files).map(([n, b]) => { writeFileSync(join(dir, n), b); return join(dir, n); });
        await press(page, '[data-tab="add"]');
        await (await page.$(`[data-file="${site}"]`)).uploadFile(...paths);
        await page.waitForFunction((s) => !/Reading/.test(document.querySelector(`[data-preview="${s}"]`).textContent), { timeout: 60000 }, site);
        return page.$eval(`[data-preview="${site}"]`, (e) => e.innerText);
    };
    const save = async (page, site) => {
        await press(page, `[data-save="${site}"]`);
        await page.waitForFunction((s) => document.querySelector(`[data-preview="${s}"]`).classList.contains('hidden') || !document.getElementById('status').classList.contains('hidden'), { timeout: 60000 }, site);
        const said = await page.$eval('#status', (e) => (e.classList.contains('hidden') ? '' : e.textContent));
        if (said) throw new Error(`Saving ${site}: ${said}`);
    };

    const p = S.makePerson('typical'), files = S.filesFor(p), pick = (re) => Object.fromEntries(Object.entries(files).filter(([n]) => re.test(n)));
    const others = (list) => list.filter((m) => m.from !== p.me).length;
    const a = await device();
    await shot(a, '1-empty');
    check('preview says who was left out', /leaving out [\d,]+ you sent/.test(await add(a, 'instagram', pick(/insta/))), true);
    await save(a, 'instagram');
    await add(a, 'youtube', pick(/takeout/)); await save(a, 'youtube');
    await add(a, 'whatsapp', pick(/WhatsApp/)); await shot(a, '2-add', '[data-source="whatsapp"]'); await save(a, 'whatsapp');
    let doc = saved();
    const want = { instagram: p.views.filter((v) => S.dayOf(v.t) >= '2026-12-07').length, instagram_dm: others(p.threads.flatMap((t) => t.messages)),
        whatsapp: others(p.chats.flatMap((c) => c.messages)), youtube: p.videos.filter((v) => !v.ad).length };
    for (const [s, n] of Object.entries(want)) check(`${s}: saved counts match the files`, totals(doc.sources[s]), n);
    const raw = JSON.stringify(doc);
    check('no names on the server', ['Sam', 'Family', 'Roommates', 'sunny', 'Kitchen'].filter((n) => raw.includes(n)), []);
    for (const site of ['whatsapp', 'instagram', 'youtube']) { await add(a, site, pick({ whatsapp: /WhatsApp/, instagram: /insta/, youtube: /takeout/ }[site])); await save(a, site); }
    check('adding every file again changes nothing', Object.values(saved().sources).map(totals), Object.values(doc.sources).map(totals));

    await press(a, '[data-tab="map"]');
    check('names show right after saving', await a.$$eval('#ov-top li', (l) => l.some((x) => /Unnamed/.test(x.textContent))), false);
    check('says Instagram covers 14 of the 30 days', /Instagram views: 14/.test(await text(a, 'ov-gaps')), true);
    await shot(a, '3-map');
    await a.$$eval('#ov-top button', (l) => l.find((b) => /Work shift/.test(b.textContent)).click());
    await press(a, '[data-choose="closed"]');
    await shot(a, '4-choice', '#ov-place');
    check('an ordinary day shows the closed road', /With the roads you've closed/.test(await text(a, 'ov-day-say')), true);
    await press(a, '[data-tab="places"]');
    await a.$$eval('#g-list li', (l) => { const g = { Family: 'Family', Ben: 'Friends', Roommates: 'Friends', 'Work shift': 'Work' }; for (const li of l) { const n = li.querySelector('.block').textContent, s = li.querySelector('select'); if (g[n] && /WhatsApp/.test(li.textContent)) { s.value = g[n]; s.dispatchEvent(new Event('change', { bubbles: true })); } } });
    await a.type('#h-name', 'That headline'); await a.select('#h-near', '5'); await press(a, '#h-add button');
    await a.type('#h-name', 'Talk with Dad'); await a.select('#h-group', 'Family'); await press(a, '#h-add button');
    await shot(a, '5-places');
    await press(a, '[data-tab="map"]'); await press(a, '[data-split="group"]'); await shot(a, '6-by-group');
    await press(a, '[data-range="7"]'); await press(a, '#ov-back'); await shot(a, '7-week-before', '#ov-map');

    // A second device: refused until the names come over.
    const b = await device();
    await press(b, '[data-tab="add"]');
    check('a second device cannot add before restoring', await b.$eval('[data-file="youtube"]', (e) => e.disabled), true);
    await press(a, '#b-save'); await a.waitForFunction(() => /A backup from/.test(document.getElementById('b-state').textContent));
    await b.reload({ waitUntil: 'load' }); await b.waitForFunction(() => !document.querySelector('[data-if-backup]').classList.contains('hidden'));
    await shot(b, '8-second-device', '#new-device');
    await press(b, '#new-device [data-restore]'); await b.waitForFunction(() => !document.querySelector('[data-file="youtube"]').disabled);
    await add(b, 'whatsapp', pick(/Family/)); await save(b, 'whatsapp');
    check('after restoring, the same chat is the same chat', Object.values(saved().sources).map(totals), Object.values(doc.sources).map(totals));

    // The dates that could be read two ways, and files that aren't right.
    const early = p.chats[0].messages.filter((m) => S.dayOf(m.t) >= '2026-12-01' && S.dayOf(m.t) <= '2026-12-09');
    await add(b, 'whatsapp', { 'WhatsApp Chat with Day first.txt': S.waText(early, { order: 'dmy', clock: 24 }) });
    await shot(b, '9-two-ways', '[data-source="whatsapp"]');
    await b.select('[data-order="0"]', 'dmy');
    check('the date switch fixes a day-first chat', /Dec 1, 2026 to Dec 9, 2026/.test(await b.$eval('[data-preview="whatsapp"]', (e) => e.innerText)), true);
    const odd = '<img src=x onerror=alert(1)>', t = +S.at('2026-12-19');
    await add(b, 'whatsapp', { 'chat.txt': S.waText([{ t, from: 'Ana' }, { t, from: odd }]) });
    await b.$eval('[data-chat="0"]', (e, v) => { e.value = v; e.dispatchEvent(new Event('change', { bubbles: true })); }, odd);
    await save(b, 'whatsapp'); await press(b, '[data-tab="map"]');
    check('a name with HTML in it is only text', await b.$$eval('.container img', (l) => l.length), 0);
    check('a wrong file says so', await add(b, 'youtube', { 'notes.zip': Buffer.from('not a zip') }), "notes.zip isn't a complete zip file. Try downloading it again.");

    // Three weeks on: what the choice did.
    const later = S.person(5, { from: '2026-12-21', to: '2027-01-10', chats: [{ name: 'Work shift', people: S.makePerson('typical').chats[2].people, perDay: 6 }] });
    const c = await device('2027-01-11T12:00:00');
    await c.evaluate((v) => localStorage.setItem('reach_local:local', v), await a.evaluate(() => localStorage.getItem('reach_local:local')));
    await c.reload({ waitUntil: 'load' }); await c.waitForFunction(() => !document.documentElement.classList.contains('tool-checking'));
    await add(c, 'whatsapp', { 'WhatsApp Chat with Work shift.txt': S.waText([...p.chats[2].messages, ...later.chats[0].messages]) }); await save(c, 'whatsapp');
    await press(c, '[data-tab="map"]'); await c.$$eval('#ov-top button', (l) => l.find((x) => /Work shift/.test(x.textContent)).click());
    check('three weeks later the card shows before and since', /Before: .* a day\. Since: .* a day/.test(await text(c, 'ov-place')), true);
    await shot(c, '10-since', '#ov-place');

    if (process.env.AXE) {   // a path to axe.min.js: accessibility problems, tab by tab
        await a.evaluate(readFileSync(process.env.AXE, 'utf8') + ';0');   // the page's policy blocks added scripts
        for (const tab of ['map', 'add', 'places', 'data']) { await press(a, `[data-tab="${tab}"]`); check(`${tab}: accessibility`, await a.evaluate(async () => (await window.axe.run('.container', { runOnly: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'] })).violations.map((v) => `${v.id}: ${v.nodes.slice(0, 3).map((n) => n.target + ' ' + (n.any[0]?.message || '')).join(' | ')}`)), []); }
    }
    for (const width of [320, 390, 1280]) {
        await a.setViewport({ width, height: 800 });
        for (const tab of ['map', 'add', 'places', 'data']) { await press(a, `[data-tab="${tab}"]`); check(`${tab} fits ${width} px`, await a.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true); }
    }
    await press(a, '[data-tab="data"]'); await press(a, '#d-all'); await press(a, '#d-all-yes'); await a.waitForFunction(() => !document.getElementById('ov-empty').classList.contains('hidden'));
    check('delete everything leaves nothing', [Object.values(saved().sources).map(totals), 'backup' in saved(), await a.evaluate(() => localStorage.getItem('reach_local:local'))], [[0, 0, 0, 0], false, null]);
    check('no errors on the page', errors, []);
} catch (e) { failed++; console.error(e); } finally {
    await browser.close();
    for (const s of servers) try { process.kill(-s.pid); } catch { /* already gone */ }
}
console.log(failed ? `${failed} failed` : 'All good', `(pictures in ${OUT})`);
process.exit(failed ? 1 : 0);
