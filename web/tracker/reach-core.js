// Reach (#263): reading data downloads and working out the numbers. No page
// code here, so it can be tested on its own (scripts/reach/core.test.mjs);
// the build puts it inside reach.html as `ReachCore` (web/pages/reach.html.ts).
//
// Everything here runs on the person's device. A reader takes the files they
// picked and gives back items, { key, name, stamp, day }:
//   key    what makes a source the same one next time (an account, a channel's
//          address, a conversation's folder), so a new display name isn't a
//          new source. Only its HMAC ever leaves the device.
//   name   what to show, on this device only
//   stamp  the moment, to notice the same item in two files picked together
//   day    YYYY-MM-DD, this device's time zone
// Message text is never looked at. Who sent a message is used once, to leave
// out the person's own, and then dropped.

export const SOURCES = ['instagram', 'instagram_dm', 'whatsapp', 'youtube'];
export const MAX_SPAN = 800;   // days per import, as REACH_MAX_SPAN_DAYS in the lambda

// ---- Dates --------------------------------------------------------------------
const pad = (n) => String(n).padStart(2, '0');
export const dayOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const parseDay = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
export const addDays = (s, n) => { const d = parseDay(s); d.setDate(d.getDate() + n); return dayOf(d); };
export const daysBetween = (a, b) => Math.round((parseDay(b) - parseDay(a)) / 86400000);
export const monday = (s) => addDays(s, -((parseDay(s).getDay() + 6) % 7));
const itemAt = (key, name, ms) => ({ key, name, stamp: Math.floor(ms / 1000), day: dayOf(new Date(ms)) });

// ---- Zip files, without a library -----------------------------------------------
// Finds the central directory and inflates only the files asked for, with the
// browser's own DecompressionStream. Handles zip64 (downloads over 4 GB).
async function bytesAt(file, start, len) { return new DataView(await file.slice(start, start + len).arrayBuffer()); }
export const isZip = (file) => /\.zip$/i.test(file.name) || file.type === 'application/zip';
export async function listZip(file) {
    const tailLen = Math.min(file.size, 65557);
    const tail = await bytesAt(file, file.size - tailLen, tailLen);
    let eocd = -1;
    for (let i = tailLen - 22; i >= 0; i--) if (tail.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error(`${file.name} isn't a complete zip file. Try downloading it again.`);
    let count = tail.getUint16(eocd + 10, true), cdSize = tail.getUint32(eocd + 12, true), cdOff = tail.getUint32(eocd + 16, true);
    if (count === 0xffff || cdSize === 0xffffffff || cdOff === 0xffffffff) {
        const loc = eocd - 20;
        if (loc < 0 || tail.getUint32(loc, true) !== 0x07064b50) throw new Error(`${file.name} couldn't be read.`);
        const z = await bytesAt(file, Number(tail.getBigUint64(loc + 8, true)), 56);
        count = Number(z.getBigUint64(32, true)); cdSize = Number(z.getBigUint64(40, true)); cdOff = Number(z.getBigUint64(48, true));
    }
    const cd = await bytesAt(file, cdOff, cdSize), dec = new TextDecoder();
    const entries = [];
    for (let p = 0, n = 0; n < count && p + 46 <= cd.byteLength; n++) {
        if (cd.getUint32(p, true) !== 0x02014b50) break;
        const method = cd.getUint16(p + 10, true), nameLen = cd.getUint16(p + 28, true), extraLen = cd.getUint16(p + 30, true), commentLen = cd.getUint16(p + 32, true);
        let comp = cd.getUint32(p + 20, true), size = cd.getUint32(p + 24, true), off = cd.getUint32(p + 42, true);
        const name = dec.decode(new Uint8Array(cd.buffer, cd.byteOffset + p + 46, nameLen));
        for (let e = p + 46 + nameLen; e + 4 <= p + 46 + nameLen + extraLen;) {   // zip64 sizes and offset
            const id = cd.getUint16(e, true), len = cd.getUint16(e + 2, true);
            if (id === 1) {
                let q = e + 4;
                if (size === 0xffffffff) { size = Number(cd.getBigUint64(q, true)); q += 8; }
                if (comp === 0xffffffff) { comp = Number(cd.getBigUint64(q, true)); q += 8; }
                if (off === 0xffffffff) off = Number(cd.getBigUint64(q, true));
            }
            e += 4 + len;
        }
        entries.push({ name, method, comp, size, off });
        p += 46 + nameLen + extraLen + commentLen;
    }
    return entries;
}
export async function readZipText(file, entry) {
    const head = await bytesAt(file, entry.off, 30);
    const start = entry.off + 30 + head.getUint16(26, true) + head.getUint16(28, true);
    const blob = file.slice(start, start + entry.comp);
    if (entry.method === 0) return blob.text();
    if (entry.method !== 8) throw new Error(`${entry.name} uses a kind of compression this page can't open.`);
    return new Response(blob.stream().pipeThrough(new DecompressionStream('deflate-raw'))).text();
}
// A picked file as a list of { name, text() }, zip or not.
async function openFile(file) {
    if (!isZip(file)) return [{ name: file.name, text: () => file.text() }];
    return (await listZip(file)).map((e) => ({ name: e.name, text: () => readZipText(file, e) }));
}

// Files picked together can be parts of one download (add them up) or
// downloads that overlap (count shared items once). Taking, for each source
// and moment, the most any one file has does the right thing for both.
export function mergeFiles(perFile) {
    if (perFile.length === 1) return perFile[0];
    const best = new Map();
    for (const items of perFile) {
        const here = new Map();
        for (const it of items) {
            const k = it.key + '\n' + it.stamp;
            (here.get(k) || here.set(k, []).get(k)).push(it);
        }
        for (const [k, list] of here) if (list.length > (best.get(k)?.length || 0)) best.set(k, list);
    }
    return [...best.values()].flat();
}

// ---- Instagram -------------------------------------------------------------------
// Instagram writes text as UTF-8 bytes read as Latin-1; turn it back.
export function igText(s) {
    s = String(s ?? '');
    if (!/[\u0080-\u00ff]/.test(s) || /[\u0100-\uffff]/.test(s)) return s;
    try { return new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(s, (c) => c.charCodeAt(0))); } catch { return s; }
}
// The posting account, wherever a label for it sits (Meta moves these around).
function igAuthor(labels) {
    const found = {};
    const walk = (v) => {
        if (Array.isArray(v)) return v.forEach(walk);
        if (!v || typeof v !== 'object') return;
        if (v.label && typeof v.value === 'string' && v.value) {
            if (/user ?name/i.test(v.label)) found.user ||= v.value;
            else if (/author|owner/i.test(v.label)) found.author ||= v.value;
        }
        walk(v.dict); walk(v.label_values);
    };
    walk(labels);
    return found.user || found.author || null;
}
// A viewed post or video: { string_map_data: { Author: { value }, Time: { timestamp } } }
// in older downloads, { timestamp, label_values: [{ label, value }] } in newer ones.
function igViews(json, out) {
    const walk = (v) => {
        if (Array.isArray(v)) return v.forEach(walk);
        if (!v || typeof v !== 'object') return;
        let author = null, ts = null;
        if (v.string_map_data && typeof v.string_map_data === 'object') {
            for (const [k, f] of Object.entries(v.string_map_data)) {
                if (/author|owner|user ?name/i.test(k) && f?.value) author = f.value;
                if (/time/i.test(k) && f?.timestamp) ts = f.timestamp;
            }
        } else if (Array.isArray(v.label_values)) { author = igAuthor(v.label_values); ts = v.timestamp; }
        else return Object.values(v).forEach(walk);
        if (!author || !ts) { out.unread++; return; }
        const name = igText(author).replace(/^@/, '');
        out.views.push(itemAt(name.toLowerCase(), '@' + name, ts * 1000));
    };
    walk(json);
}
const IG_VIEW = /(posts_viewed|videos_watched|reels?_viewed|viewed_reels|stories_viewed)[^/]*\.(json|html)$/i;
const IG_MSG = /(?:messages\/(?:inbox|message_requests)\/([^/]+)\/|^)message_\d+\.(json|html)$/i;
export async function readInstagram(files) {
    const perFile = [], threads = new Map();
    let seen = 0, html = 0, facebook = 0, unread = 0;
    for (const file of files) {
        const out = { views: [], messages: [], unread: 0 };
        for (const e of await openFile(file)) {
            const view = IG_VIEW.exec(e.name), msg = !view && IG_MSG.exec(e.name);
            if (!view && !msg) continue;
            if (/facebook/i.test(e.name)) { facebook++; continue; }   // one Meta download can hold both apps
            if (/html$/i.test(e.name)) { html++; continue; }
            seen++;
            let json;
            try { json = JSON.parse(await e.text()); } catch { out.unread++; continue; }
            if (view) { igViews(json, out); continue; }
            // By folder, not title: several people can share a name ("Instagram User").
            const people = (json.participants || []).map((p) => igText(p?.name));
            const key = String(json.thread_path || msg[1] || igText(json.title)).replace(/^.*\//, '');
            const title = igText(json.title) || people.join(', ') || 'A conversation';
            threads.set(key, { title, people });
            for (const m of json.messages || []) if (m?.timestamp_ms) out.messages.push({ ...itemAt(key, title, m.timestamp_ms), from: igText(m.sender_name) });
        }
        unread += out.unread;
        perFile.push(out);
    }
    if (!seen) {
        if (html) throw new Error('This download is in HTML. Ask Instagram for it again with the format set to JSON.');
        if (facebook) throw new Error('This looks like a Facebook download. Reach reads Instagram ones for now.');
        throw new Error('This download has no posts viewed, videos watched or messages. Ask Instagram for JSON with Ads information and Messages ticked.');
    }
    return { views: mergeFiles(perFile.map((f) => f.views)), messages: mergeFiles(perFile.map((f) => f.messages)),
             people: countSenders(perFile.flatMap((f) => f.messages)), me: guessMe([...threads.values()]), unread };
}

// ---- Which one is you -----------------------------------------------------------------
// What you sent didn't reach you, so it isn't counted. In every conversation of
// a download you're the one who is always there.
export function guessMe(chats, remembered) {
    if (remembered && chats.some((c) => c.people.includes(remembered))) return remembered;
    const seen = new Map();
    for (const c of chats) for (const p of new Set(c.people)) seen.set(p, (seen.get(p) || 0) + 1);
    const [first, second] = [...seen].sort((a, b) => b[1] - a[1]);
    if (first && first[1] > 1 && first[1] > chats.length / 2 && first[1] > (second?.[1] || 0)) return first[0];
    // One-on-one, named after the other person: you're the one who isn't.
    const answers = new Set(chats.filter((c) => c.people.length === 2 && c.people.some((p) => same(p, c.title)))
        .map((c) => c.people.find((p) => !same(p, c.title))));
    return answers.size === 1 ? [...answers][0] : null;
}
const same = (a, b) => String(a).trim().toLowerCase() === String(b).trim().toLowerCase();
function countSenders(items) {
    const n = new Map();
    for (const it of items) n.set(it.from, (n.get(it.from) || 0) + 1);
    return [...n].sort((a, b) => b[1] - a[1]).map(([name, count]) => ({ name, count }));
}

// ---- YouTube ------------------------------------------------------------------------
const NO_CHANNEL = { key: '(none)', name: 'Removed or private videos' };
// A channel's address stays the same when its name changes.
const ytItem = (name, url, ms) => {
    const id = /youtube\.com\/((?:channel\/|user\/|c\/|@)[^/?#"]+)/i.exec(url || '')?.[1];
    const who = name ? { key: id || name.toLowerCase(), name } : NO_CHANNEL;
    return itemAt(who.key, who.name, ms);
};
function ytFromJson(list, out) {
    for (const v of Array.isArray(list) ? list : []) {
        if ((v?.details || []).some((d) => /google ads/i.test(d?.name || ''))) continue;
        const t = Date.parse(v?.time);
        if (isNaN(t)) { out.unread++; continue; }
        out.items.push(ytItem(v.subtitles?.[0]?.name, v.subtitles?.[0]?.url, t));
    }
}
// Takeout's HTML history is read as text, never parsed as HTML: each entry is
// an "outer-cell" whose content cell holds the video link, the channel link
// and the time, separated by <br>.
const HTML_ENTITY = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };
const codePoint = (n, m) => (n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : m);
// The text between tags, joined (a tag's own text never gets in).
const htmlText = (s) => Array.from(s.matchAll(/(?:^|>)([^<>]*)/g), (m) => m[1]).join('').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) =>
    e[0] === '#' ? codePoint(e[1].toLowerCase() === 'x' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10), m) : (HTML_ENTITY[e.toLowerCase()] ?? m));
function ytFromHtml(html, out) {
    for (const cell of html.split(/class="outer-cell/).slice(1)) {
        if (/From Google Ads/i.test(cell)) continue;
        const body = /class="content-cell[^"]*"[^>]*>([\s\S]*?)<\/div>/.exec(cell);
        if (!body) continue;
        const links = [...body[1].matchAll(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi)].map((m) => ({ url: /href="([^"]*)"/i.exec(m[1])?.[1], text: htmlText(m[2]).trim() }));
        const lines = body[1].split(/<br\s*\/?>/i).map((l) => htmlText(l).replace(/[\u202f\u00a0]/g, ' ').trim()).filter(Boolean);
        const t = Date.parse((lines.pop() || '').replace(/\s+[A-Z]{2,5}$/, ''));
        if (isNaN(t)) { out.unread++; continue; }
        out.items.push(ytItem(links[1]?.text, links[1]?.url, t));
    }
}
export async function readYouTube(files) {
    const perFile = [];
    let unread = 0, found = false;
    for (const file of files) {
        const out = { items: [], unread: 0 };
        const entries = (await openFile(file)).filter((e) => /\.(json|html)$/i.test(e.name));
        // Takeout names its files in the account's language, so without the
        // English name, look for the file that lists watched videos.
        let hits = entries.filter((e) => /watch-history[^/]*\.(json|html)$/i.test(e.name));
        if (!hits.length) for (const e of entries) {
            const start = (await e.text()).slice(0, 4000);
            if (/youtube\.com\/watch\?v/.test(start) && !/search_query/.test(start)) hits.push(e);
        }
        for (const e of hits) {
            found = true;
            const text = await e.text();
            if (/html$/i.test(e.name)) { ytFromHtml(text, out); continue; }
            try { ytFromJson(JSON.parse(text), out); } catch { throw new Error(`${e.name} is cut short or damaged. Try downloading it again.`); }
        }
        unread += out.unread;
        perFile.push(out.items);
    }
    if (!found) throw new Error('No watch history found. In Takeout, include YouTube history.');
    return { items: mergeFiles(perFile), unread };
}

// ---- WhatsApp ----------------------------------------------------------------------------
// "Export chat" text, in the phone's own language and date order:
//   Android  12/20/26, 7:38 PM - Name: text      iPhone  [20/12/2026, 19:38:12] Name: text
// Lines without "Name:" are notices (joins, encryption); lines without a date
// continue a message.
const WA_LINE = /^\[?(\d{1,4})\s?[./-]\s?(\d{1,2})\s?[./-]\s?(\d{1,4})\.?[,\s]+(?:[^\d\s[\]]{1,3}\.?\s+)?(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?([^\d[\]:]{0,12}?)(?:\]\s*|\s+[-–]\s+|\s*,\s*)([^:]{1,80}?)\s?:(?:\s|$)/;
// Arabic, Persian and Devanagari digits, invisible direction marks, odd spaces.
const plain = (line) => line.replace(/[\u200e\u200f\u202a-\u202e]/g, '').replace(/[\u202f\u00a0]/g, ' ').replace(/،/g, ',')
    .replace(/[\u0660-\u0669\u06f0-\u06f9\u0966-\u096f]/g, (c) => { const n = c.charCodeAt(0); return n < 0x700 ? n & 15 : n - 0x966; });
const ORDERS = { mdy: [2, 0, 1], dmy: [2, 1, 0], ymd: [0, 1, 2] };   // where year, month and day sit
function rowDay(row, order) {
    const [y, m, d] = ORDERS[order].map((i) => row.n[i]);
    const year = y < 100 ? y + 2000 : y, date = new Date(year, m - 1, d);
    return date.getMonth() === m - 1 && date.getDate() === d ? dayOf(date) : null;
}
// Is 5/12 May 12 or 5 December? The dates themselves usually settle it: an
// order that gives impossible days, runs backwards or lands in the future is
// wrong. When both fit, use the usual order here and say so (sure: false).
export function dateOrder(rows, usual = 'mdy', today = dayOf(new Date())) {
    if (rows[0].n[0] > 31) return { order: 'ymd', sure: true };
    const faults = (order) => {
        let bad = 0, last = '';
        for (const r of rows) {
            const day = rowDay(r, order);
            if (!day || day > addDays(today, 1) || day < last) bad++;
            else last = day;
        }
        return bad;
    };
    const m = faults('mdy'), d = faults('dmy');
    if (m !== d) return { order: m < d ? 'mdy' : 'dmy', sure: true };
    return { order: usual, sure: rows.every((r) => r.n[0] === r.n[1]) };
}
/** The date order this device's language uses. */
export function usualOrder(locale) {
    const parts = new Intl.DateTimeFormat(locale).formatToParts(new Date(2026, 11, 25)).map((p) => p.type);
    return parts.indexOf('day') < parts.indexOf('month') ? 'dmy' : 'mdy';
}
export function readWhatsAppText(text, name, usual) {
    const rows = [];
    for (const raw of text.split(/\r?\n/)) {
        const m = WA_LINE.exec(plain(raw));
        // 'Ana changed the group name to "Trip: Hawaii"' has a colon too.
        if (m && !/["“”«»]/.test(m[8])) rows.push({ n: [+m[1], +m[2], +m[3]], time: m[4] + m[5] + (m[6] || '') + (m[7] || '').trim(), from: m[8].trim() });
    }
    if (!rows.length) return null;
    // iPhone files some notices under the group's own name.
    const others = new Set(rows.map((r) => r.from).filter((f) => !same(f, name)));
    const kept = others.size > 1 ? rows.filter((r) => !same(r.from, name)) : rows;
    return { name, rows: kept, people: countSenders(kept), ...dateOrder(kept, usual) };
}
// "WhatsApp Chat with Mom (1).txt": the (1) is the phone's, for a second download.
export function waChatName(fileName) {
    const base = fileName.replace(/\.(txt|zip)$/i, '').replace(/\s?\(\d{1,2}\)$/, '');
    const m = /WhatsApp Chat (?:with|-)\s*(.+)$/i.exec(base);
    return (m ? m[1] : base === '_chat' ? '' : base).trim();
}
export async function readWhatsApp(files, usual) {
    const chats = [];
    for (const file of files) {
        const txt = (await openFile(file)).find((e) => /\.txt$/i.test(e.name));
        const chat = txt && readWhatsAppText(await txt.text(), waChatName(file.name), usual);
        if (!chat) throw new Error(`${file.name} doesn't look like a WhatsApp chat export.`);
        chats.push({ file: file.name, ...chat });
    }
    return chats;
}
export const chatsForGuess = (chats) => chats.map((c) => ({ title: c.name, people: c.people.map((p) => p.name) }));
export function chatItems(chat) {
    const key = chat.name.trim().toLowerCase();
    return chat.rows.flatMap((r) => { const day = rowDay(r, chat.order); return day ? [{ key, name: chat.name.trim(), stamp: day + r.time, day, from: r.from }] : []; });
}

// ---- Counting ------------------------------------------------------------------------------
// Items to { from, to, days: { day: { key: count } }, names: { key: name } }.
// The range covers everything in the file, the person's own messages included,
// since a day when only they wrote is still a day the download covers.
export function countDays(items, me = null) {
    const days = {}, names = {};
    let from = null, to = null, count = 0, own = 0;
    for (const it of items) {
        if (!from || it.day < from) from = it.day;
        if (!to || it.day > to) to = it.day;
        if (me && it.from === me) { own++; continue; }
        names[it.key] = it.name;
        const row = (days[it.day] ||= {});
        row[it.key] = (row[it.key] || 0) + 1;
        count++;
    }
    return { from, to, days, names, items: count, own, sources: Object.keys(names).length };
}
// The server takes at most MAX_SPAN days at a time, so a long history goes in pieces.
export function splitSpan({ from, to, days }, max = MAX_SPAN) {
    const parts = [];
    for (let a = from; a <= to; a = addDays(a, max)) {
        const end = addDays(a, max - 1), b = end < to ? end : to;
        parts.push({ from: a, to: b, days: Object.fromEntries(Object.entries(days).filter(([d]) => d >= a && d <= b)) });
    }
    return parts;
}

// ---- The numbers ------------------------------------------------------------------------------
/** The saved file with its days opened up: { source: { days: { day: { id: n } }, spans } }. */
export function openDoc(doc) {
    const out = {};
    for (const s of SOURCES) {
        const src = doc?.sources?.[s] || {}, ids = src.ids || [], days = {};
        for (const [day, row] of Object.entries(src.days || {})) {
            const r = (days[day] = {});
            for (let i = 0; i < row.length; i += 2) r[ids[row[i]]] = row[i + 1];
        }
        out[s] = { days, spans: spansOf(src.imports || [], s === 'whatsapp') };
    }
    return out;
}
// The days a site's downloads cover, as joined [from, to] ranges. WhatsApp
// comes a chat at a time and a quiet chat ends early, so there it's first to last.
export function spansOf(imports, whole) {
    const list = imports.map((i) => [i.from, i.to]).sort((a, b) => (a[0] < b[0] ? -1 : 1)), out = [];
    for (const [a, b] of list) {
        const last = out[out.length - 1];
        if (last && (whole || a <= addDays(last[1], 1))) { if (b > last[1]) last[1] = b; } else out.push([a, b]);
    }
    return out;
}
const covered = (spans, from, to) => spans.reduce((n, [a, b]) => {
    const x = a > from ? a : from, y = b < to ? b : to;
    return x <= y ? n + daysBetween(x, y) + 1 : n;
}, 0);
export const isCovered = (spans, day) => spans.some(([a, b]) => a <= day && day <= b);

/** The latest `range` days any download covers (0: all of them), or null. */
export function windowOf(data, range, sources = SOURCES) {
    const spans = sources.flatMap((s) => data[s].spans);
    if (!spans.length) return null;
    const to = spans.reduce((a, s) => (s[1] > a ? s[1] : a), ''), first = spans.reduce((a, s) => (s[0] < a ? s[0] : a), to);
    const from = range ? addDays(to, 1 - range) : first;
    return { from, to, days: daysBetween(from, to) + 1 };
}
// Everything the views draw, for one stretch of days. Rates divide by the days
// a site's downloads cover, not by the whole stretch: two weeks of Instagram
// in a 90-day view is still two weeks' worth a day, not a sixth of it.
export function measure(data, { from, to }, sources = SOURCES) {
    const places = new Map(), site = {};
    for (const s of sources) {
        const cover = covered(data[s].spans, from, to);
        let total = 0, active = 0;
        for (const [day, row] of Object.entries(data[s].days)) {
            if (day < from || day > to) continue;
            active++;
            for (const [id, n] of Object.entries(row)) {
                total += n;
                const p = places.get(id) || places.set(id, { id, source: s, total: 0, days: 0 }).get(id);
                p.total += n; p.days++;
            }
        }
        site[s] = { total, active, covered: cover, perDay: cover ? total / cover : 0, perActive: active ? total / active : 0 };
    }
    for (const p of places.values()) p.perDay = p.total / Math.max(1, site[p.source].covered);
    const sum = (k) => sources.reduce((a, s) => a + site[s][k], 0);
    const total = sum('total'), breadth = places.size, perDay = sum('perDay'), perActive = sum('perActive');
    return { places: [...places.values()].sort((a, b) => b.total - a.total), site, total, breadth, perDay, perWeek: perDay * 7,
             depth: breadth ? total / breadth : 0, gapMin: perActive ? (16 * 60) / perActive : null };   // over a 16-hour waking day
}
/** How a place changed: a day on average before a date, and since. Null without a week on each side. */
export function sinceThen(data, source, ids, when, { back = 28 } = {}) {
    const { days, spans } = data[source], set = new Set(ids);
    const rate = (from, to) => {
        const n = covered(spans, from, to);
        if (n < 7) return null;
        let t = 0;
        for (const [day, row] of Object.entries(days)) if (day >= from && day <= to) for (const [id, c] of Object.entries(row)) if (set.has(id)) t += c;
        return t / n;
    };
    const last = spans.length ? spans[spans.length - 1][1] : '';
    if (!last || last <= when) return null;
    const before = rate(addDays(when, -back), addDays(when, -1)), after = rate(addDays(when, 1), last);
    return before === null || after === null ? null : { before, after };
}
