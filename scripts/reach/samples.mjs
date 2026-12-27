#!/usr/bin/env node
// Made-up data downloads for Reach (#263): the same files Instagram, Google
// Takeout and WhatsApp hand people, built from invented people and seeded
// random numbers, so every run makes the same files and the right answer is
// known. The tests (core.test.mjs) and the stress run (stress.mjs) use these,
// and you can write a set to try on the page by hand:
//
//   node scripts/reach/samples.mjs [folder]     (default: build/reach-samples)
//
// Nobody here is real, and no real download is ever put in this repo.
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateRawSync, crc32 } from 'node:zlib';

const DAY = 86400000;
const pad = (n, w = 2) => String(n).padStart(w, '0');
export const at = (day, h = 12, m = 0, s = 0) => { const [y, mo, d] = day.split('-').map(Number); return new Date(y, mo - 1, d, h, m, s); };
export const dayOf = (t) => { const d = new Date(t); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
export const addDays = (day, n) => { const d = at(day); d.setDate(d.getDate() + n); return dayOf(d); };
export const span = (from, to) => Math.round((at(to) - at(from)) / DAY) + 1;

/** Seeded random numbers (mulberry32). */
export function random(seed) {
  let a = seed >>> 0;
  const next = () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  const r = { next, int: (lo, hi) => lo + Math.floor(next() * (hi - lo + 1)), pick: (list) => list[Math.floor(next() * list.length)] };
  // Poisson for small means, normal for large ones.
  r.poisson = (mean) => {
    if (mean > 40) return Math.max(0, Math.round(mean + Math.sqrt(mean) * Math.sqrt(-2 * Math.log(1 - next())) * Math.cos(2 * Math.PI * next())));
    let k = 0, p = Math.exp(-mean), s = p; const u = next();
    while (u > s && k < 500) { k++; p *= mean / k; s += p; }
    return k;
  };
  // A few sources send most of it: rank r gets a share of about 1/r.
  r.zipf = (n) => Math.min(n - 1, Math.floor(Math.exp(next() * Math.log(n + 1)) - 1));
  return r;
}

// ---- Zip files --------------------------------------------------------------
// store: no compression. zip64: sizes and offsets in the zip64 fields, as in
// downloads over 4 GB, without needing 4 GB.
export function zip(files, { store = false, zip64 = false, comment = '' } = {}) {
  const parts = [], central = [];
  let offset = 0;
  const u = (...pairs) => { const b = Buffer.alloc(pairs.reduce((n, [size]) => n + size, 0)); let p = 0; for (const [size, v] of pairs) { if (size === 8) b.writeBigUInt64LE(BigInt(v), p); else b.writeUIntLE(v, p, size); p += size; } return b; };
  const entries = Object.entries(files);
  for (const [name, content] of entries) {
    const raw = Buffer.from(content), data = store ? raw : deflateRawSync(raw), n = Buffer.from(name), crc = crc32(raw), method = store ? 0 : 8;
    const big = 0xffffffff;
    const extra = zip64 ? u([2, 1], [2, 24], [8, raw.length], [8, data.length], [8, offset]) : Buffer.alloc(0);
    const local = Buffer.concat([u([4, 0x04034b50], [2, 45], [2, 0x800], [2, method], [4, 0], [4, crc], [4, data.length], [4, raw.length], [2, n.length], [2, 0]), n]);
    central.push(u([4, 0x02014b50], [2, 45], [2, 45], [2, 0x800], [2, method], [4, 0], [4, crc], [4, zip64 ? big : data.length], [4, zip64 ? big : raw.length],
      [2, n.length], [2, extra.length], [2, 0], [2, 0], [2, 0], [4, 0], [4, zip64 ? big : offset]), n, extra);
    parts.push(local, data);
    offset += local.length + data.length;
  }
  const cd = Buffer.concat(central), note = Buffer.from(comment);
  if (zip64) {
    parts.push(cd, u([4, 0x06064b50], [8, 44], [2, 45], [2, 45], [4, 0], [4, 0], [8, entries.length], [8, entries.length], [8, cd.length], [8, offset]),
      u([4, 0x07064b50], [4, 0], [8, offset + cd.length], [4, 1]), u([4, 0x06054b50], [2, 0], [2, 0], [2, 0xffff], [2, 0xffff], [4, 0xffffffff], [4, 0xffffffff], [2, note.length]), note);
  } else parts.push(cd, u([4, 0x06054b50], [2, 0], [2, 0], [2, entries.length], [2, entries.length], [4, cd.length], [4, offset], [2, note.length]), note);
  return Buffer.concat(parts);
}

// ---- Writers: a list of events in, the site's own file format out ---------------
// Instagram writes text as UTF-8 bytes read back as Latin-1.
const garble = (s) => Buffer.from(s, 'utf8').toString('latin1');

/** views: [{ t, author }]. layout 'old' (string_map_data) or 'new' (label_values). */
export function igViewsFile(views, { layout = 'new', root = 'impressions_history_posts_seen' } = {}) {
  const rows = views.map((v) => {
    const ts = Math.floor(v.t / 1000), value = garble(v.author);
    return layout === 'old' ? { title: '', media_map_data: {}, string_map_data: { Author: { href: '', value, timestamp: 0 }, Time: { href: '', value: '', timestamp: ts } } }
      : { timestamp: ts, media: [], label_values: [{ label: 'Author', value }, { label: 'URL', value: 'https://www.instagram.com/p/x/', href: '' }], fbid: '1' };
  });
  return JSON.stringify(layout === 'old' ? { [root]: rows } : rows);
}
/** One conversation: messages [{ t, from }]. */
export function igThreadFile({ title, people, messages, folder }) {
  return JSON.stringify({
    participants: people.map((name) => ({ name: garble(name) })),
    messages: messages.map((m) => ({ sender_name: garble(m.from), timestamp_ms: +m.t, content: 'made-up text', is_geoblocked_for_viewer: false })).reverse(),
    title: garble(title), is_still_participant: true, thread_path: 'inbox/' + folder, magic_words: [],
  });
}
/** A whole Instagram download. threads: [{ title, people, messages, folder }]. */
export function igZip({ views = [], videos = [], threads = [], layout = 'new' }, opts) {
  const files = {};
  const dir = 'ads_information/ads_and_topics/';
  if (views.length) files[dir + 'posts_viewed.json'] = igViewsFile(views, { layout });
  if (videos.length) files[dir + 'videos_watched.json'] = igViewsFile(videos, { layout, root: 'impressions_history_videos_watched' });
  for (const t of threads) files[`your_instagram_activity/messages/inbox/${t.folder}/message_1.json`] = igThreadFile(t);
  files['personal_information/personal_information/personal_information.json'] = '{}';
  return zip(files, opts);
}

/** YouTube watch history: [{ t, channel, url?, ad?, removed?, header? }]. */
export const ytUrl = (channel) => 'https://www.youtube.com/channel/UC' + Buffer.from(channel).toString('base64url').padEnd(22, 'x').slice(0, 22);
export const ytJson = (videos) => JSON.stringify(videos.map((v) => ({
  header: v.header || 'YouTube', title: v.removed ? 'Watched a video that has been removed' : 'Watched a made-up video',
  titleUrl: 'https://www.youtube.com/watch?v=abcdefghijk',
  ...(v.removed || v.ad ? {} : { subtitles: [{ name: v.channel, url: v.url || ytUrl(v.channel) }] }),
  time: new Date(v.t).toISOString(), products: ['YouTube'], ...(v.ad ? { details: [{ name: 'From Google Ads' }] } : {}), activityControls: ['YouTube watch history'],
})));
const html = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/'/g, '&#39;');
export const ytHtml = (videos) => '<html><body><div class="mdl-grid">' + videos.map((v) => {
  const d = new Date(v.t), h = d.getHours();
  const when = `${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}, ${h % 12 || 12}:${pad(d.getMinutes())}:${pad(d.getSeconds())}\u202f${h < 12 ? 'AM' : 'PM'} EST`;
  return `<div class="outer-cell mdl-cell mdl-cell--12-col mdl-shadow--2dp"><div class="mdl-grid"><div class="header-cell mdl-cell mdl-cell--12-col"><p class="mdl-typography--title">YouTube<br></p></div>` +
    `<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Watched\u00a0<a href="https://www.youtube.com/watch?v=abcdefghijk">A &lt;b&gt;made-up&lt;/b&gt; video</a><br>` +
    `${v.removed ? '' : `<a href="${v.url || ytUrl(v.channel)}">${html(v.channel)}</a><br>`}${when}<br></div><div class="content-cell mdl-cell mdl-cell--12-col mdl-typography--caption"><b>Products:</b><br>&emsp;YouTube<br>${v.ad ? '<b>Details:</b><br>&emsp;From Google Ads<br>' : ''}</div></div></div>`;
}).join('') + '</div></body></html>';
export const takeoutZip = (videos, opts) => zip({ 'Takeout/archive_browser.html': '<html></html>', 'Takeout/YouTube and YouTube Music/history/watch-history.json': ytJson(videos) }, opts);

/** WhatsApp "Export chat". messages: [{ t, from, text?, notice? }]. order: 'mdy' | 'dmy' | 'ymd'. */
export function waText(messages, { phone = 'android', order = 'mdy', clock = 12, sep = '/', year = 2 } = {}) {
  const line = (m) => {
    const d = new Date(m.t), D = d.getDate(), M = d.getMonth() + 1, Y = year === 2 ? pad(d.getFullYear() % 100) : d.getFullYear(), h = d.getHours();
    const two = order === 'mdy' ? (n) => n : pad;
    const date = (order === 'mdy' ? [M, D, Y] : order === 'dmy' ? [two(D), two(M), Y] : [d.getFullYear(), two(M), two(D)]).join(sep);
    const sec = phone === 'iphone' ? ':' + pad(d.getSeconds()) : '';
    const time = clock === 12 ? `${h % 12 || 12}:${pad(d.getMinutes())}${sec}\u202f${h < 12 ? 'AM' : 'PM'}` : `${pad(h)}:${pad(d.getMinutes())}${sec}`;
    const body = m.notice ? m.notice : `${m.from}: ${m.text ?? 'made-up text'}`;
    return phone === 'iphone' ? `[${date}, ${time}] ${body}` : `${date}, ${time} - ${body}`;
  };
  return messages.map(line).join(phone === 'iphone' ? '\r\n' : '\n') + '\n';
}

// ---- People -------------------------------------------------------------------
// What reaches one invented person, event by event. rates are per day.
// Hours follow a waking day (7 to 23) with evening scrolling and group-chat bursts.
const FIRST = 'Ana Ben Chloe Dev Esi Finn Gita Hugo Ines Jun Kofi Lena Milo Nadia Omar Priti Quinn Rosa Sami Tara Uma Vik Wren Yara Zane'.split(' ');
// Made-up accounts and channels, a different one for every number.
const ONE = 'sunny slow little wild quiet paper river lemon midnight copper cloud velvet'.split(' '), TWO = 'kitchen trails sketches garden records motors pottery birds cinema bakes surf letters'.split(' ');
const words = (i) => [ONE[i % 12], TWO[(i * 7 + Math.floor(i / 12)) % 12], i >= 144 ? String(Math.floor(i / 144)) : ''];
const handle = (i) => words(i).filter(Boolean).join('.');
const channel = (i) => words(i + 5).filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1)).join(' ');
export function person(seed, { from, to, me = 'Sam Rivera', ig = null, dms = 0, yt = null, chats = [] }) {
  const r = random(seed), days = span(from, to), out = { me, from, to, views: [], threads: [], videos: [], chats: [] };
  const evening = () => { const h = r.next() < 0.6 ? 18 + r.next() * 5 : 7 + r.next() * 16; return [Math.floor(h), r.int(0, 59), r.int(0, 59)]; };
  const spread = (day, mean, make) => { for (let i = r.poisson(mean); i > 0; i--) make(+at(day, ...evening())); };
  for (let i = 0; i < dms; i++) {
    const who = FIRST[i % FIRST.length] + (i >= FIRST.length ? ' ' + i : '');
    out.threads.push({ title: who, folder: who.toLowerCase().replace(' ', '') + '_' + (1000 + i), people: [who, me], messages: [] });
  }
  for (const c of chats) out.chats.push({ ...c, messages: [] });
  for (let i = 0; i < days; i++) {
    const day = addDays(from, i);
    if (ig) spread(day, ig.perDay, (t) => out.views.push({ t, author: handle(r.zipf(ig.accounts)) }));
    if (yt) spread(day, yt.perDay, (t) => out.videos.push({ t, channel: channel(r.zipf(yt.channels)), ad: r.next() < 0.05, removed: r.next() < 0.03 }));
    for (const th of out.threads) if (r.next() < 0.15) for (let n = r.int(1, 8), t = +at(day, ...evening()); n > 0; n--) th.messages.push({ t: (t += r.int(20, 400) * 1000), from: r.pick(th.people) });
    for (const c of out.chats) {
      // Chats come in bursts: a few conversations a day, many messages in each.
      let left = r.poisson(c.perDay);
      while (left > 0) {
        let t = +at(day, ...evening());
        for (let n = Math.min(left, r.int(1, 25)); n > 0; n--, left--) {
          t += r.int(2, 90) * 1000;
          if (dayOf(t) === day) c.messages.push({ t, from: r.next() < (c.mine ?? 1 / (c.people.length + 1)) ? me : r.pick(c.people) });
        }
      }
    }
  }
  for (const list of [out.views, out.videos, ...out.threads.map((t) => t.messages), ...out.chats.map((c) => c.messages)]) list.sort((a, b) => a.t - b.t);
  out.threads = out.threads.filter((t) => t.messages.length);
  return out;
}
// n people, or a one-on-one chat named after the other person.
const group = (name, n, perDay, extra = {}) => ({ name, people: n === 1 ? [name] : FIRST.slice(0, n), perDay, ...extra });
const TO = '2026-12-20';
export const PEOPLE = {
  quiet: { what: 'Light use: a few videos, a family chat', seed: 1, from: '2026-11-01', to: TO, ig: { perDay: 12, accounts: 60 }, dms: 2, yt: { perDay: 2, channels: 25 }, chats: [group('Family', 4, 6), group('Ana', 1, 3, { mine: 0.5 })] },
  typical: { what: 'Daily scrolling, a few busy chats', seed: 2, from: '2026-09-01', to: TO, ig: { perDay: 90, accounts: 400 }, dms: 8, yt: { perDay: 9, channels: 120 }, chats: [group('Family', 5, 14), group('Roommates', 3, 22), group('Work shift', 9, 30), group('Ben', 1, 12, { mine: 0.5 })] },
  loud: { what: 'Heavy use: always-on groups and feeds', seed: 3, from: '2026-01-01', to: TO, ig: { perDay: 320, accounts: 4000 }, dms: 30, yt: { perDay: 35, channels: 700 }, chats: [group('Neighborhood', 24, 160), group('Team', 15, 120), group('Cousins', 12, 70), group('Family', 6, 25), group('Chloe', 1, 40, { mine: 0.5 }), group('Gym', 10, 35)] },
};
export const makePerson = (id) => person(PEOPLE[id].seed, PEOPLE[id]);

/** Every file a person would hand Reach. Instagram only keeps about two weeks of views. */
export function filesFor(p, { viewsFrom = addDays(p.to, -13), wa = {} } = {}) {
  const files = {
    [`instagram-${p.me.toLowerCase().replace(' ', '')}.zip`]: igZip({ views: p.views.filter((v) => dayOf(v.t) >= viewsFrom), threads: p.threads }),
    'takeout.zip': takeoutZip([...p.videos].reverse()),
  };
  for (const c of p.chats) files[`WhatsApp Chat with ${c.name}.txt`] = waText([{ t: c.messages[0].t, notice: 'Messages and calls are end-to-end encrypted. Only people in this chat can read, listen to, or share them.' }, ...c.messages], wa);
  return files;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const out = process.argv[2] || join(dirname(fileURLToPath(import.meta.url)), '../../build/reach-samples');
  const save = (dir, files) => { mkdirSync(join(out, dir), { recursive: true }); for (const [n, b] of Object.entries(files)) writeFileSync(join(out, dir, n), b); console.log(`${dir}/  ${Object.keys(files).length} files`); };
  for (const id of Object.keys(PEOPLE)) save(id, filesFor(makePerson(id)));
  const p = makePerson('typical'), chat = p.chats[0], early = chat.messages.filter((m) => dayOf(m.t) >= '2026-12-01' && dayOf(m.t) <= '2026-12-09');
  const cut = (a, b) => p.videos.filter((v) => dayOf(v.t) >= a && dayOf(v.t) <= b);
  save('tricky', {
    'WhatsApp Chat with Day first.txt': waText(early, { order: 'dmy', clock: 24, year: 4 }),
    'WhatsApp Chat - iPhone.zip': zip({ '_chat.txt': waText(chat.messages, { phone: 'iphone' }) }),
    'watch-history.html': ytHtml(p.videos.slice(-300).reverse()),
    'takeout-1-sep-to-oct.zip': takeoutZip(cut('2026-09-01', '2026-10-31')),
    'takeout-2-oct-to-dec.zip': takeoutZip(cut('2026-10-15', '2026-12-20')),
    'instagram-old-layout.zip': igZip({ views: p.views.slice(-500), layout: 'old' }),
    'instagram-html-by-mistake.zip': zip({ 'ads_information/ads_and_topics/posts_viewed.html': '<html></html>' }),
  });
  // Android screen time, as UsageDirectPlus saves it. Not awaited here: that
  // module uses this one, which has to finish loading first.
  import('./android-sample.mjs').then(async ({ usageExport }) => {
    const phone = await usageExport({ days: 30 }), zipped = await usageExport({ days: 30, gzip: true });
    save('android', { [phone.name]: phone.bytes, [zipped.name]: zipped.bytes });
    console.log(`Written to ${out}`);
  });
}
