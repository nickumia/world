#!/usr/bin/env node
// How Reach holds up for a light, a typical and a heavy person: how long a
// download takes to read, how much is saved, when the file's limit is
// reached, and how far "speed" is from what a phone would have felt.
//   npm run reach:stress
import * as C from '../../web/tracker/reach-core.js';
import * as S from './samples.mjs';

const LIMIT = 4_500_000, MB = 1e6, rows = [];
const timed = async (f) => { const t = performance.now(), v = await f(); return [v, performance.now() - t]; };
for (const id of Object.keys(S.PEOPLE)) {
    const p = S.makePerson(id), days = S.span(p.from, p.to), all = S.filesFor(p, { viewsFrom: p.from });
    const files = Object.entries(all).map(([n, b]) => new File([b], n)), of = (re) => files.filter((f) => re.test(f.name));
    const [read, ms] = await timed(async () => ({ ig: await C.readInstagram(of(/insta/)), yt: await C.readYouTube(of(/takeout/)), wa: await C.readWhatsApp(of(/WhatsApp/), 'mdy') }));
    const jobs = { instagram: [read.ig.views], instagram_dm: [read.ig.messages], youtube: [read.yt.items], whatsapp: read.wa.map(C.chatItems) };
    const doc = { sources: {} }; let names = 0;
    for (const [s, lists] of Object.entries(jobs)) {
        const place = {}, out = {}, imports = [];
        for (const items of lists) {
            const c = C.countDays(items, p.me);
            names += c.sources; imports.push({ from: c.from, to: c.to });
            // Ids are 16 hex on the server; a padded number is the same size.
            for (const [d, row] of Object.entries(c.days)) for (const [k, n] of Object.entries(row)) { const i = (place[k] ??= Object.keys(place).length); (out[d] ||= []).push(i, n); }
        }
        doc.sources[s] = { ids: Object.values(place).map((i) => String(i).padStart(16, '0')), days: out, imports };
    }
    const size = JSON.stringify(doc).length, data = C.openDoc(doc), w = C.windowOf(data, 30);
    const [m, draw] = await timed(() => C.measure(data, w));
    // What the phone felt: gaps between arrivals over the same 30 days.
    const times = [...p.views, ...p.videos.filter((v) => !v.ad), ...[...p.threads, ...p.chats].flatMap((c) => c.messages.filter((x) => x.from !== p.me))].map((x) => +x.t).filter((t) => S.dayOf(t) >= w.from).sort((a, b) => a - b);
    const gaps = times.slice(1).map((t, i) => (t - times[i]) / 60000).sort((a, b) => a - b), close = gaps.filter((g) => g <= 2).length / gaps.length;
    rows.push({ person: id, days, 'things a day': Math.round(m.perDay), places: names, 'read ms': Math.round(ms), 'draw ms': Math.round(draw), 'saved MB a year': +((size / days) * 365 / MB).toFixed(2),
        'years to the limit': Math.round(LIMIT / ((size / days) * 365)), 'speed: evenly (min)': +m.gapMin.toFixed(1), 'median gap (min)': +gaps[gaps.length >> 1].toFixed(1), 'within 2 min of the last': Math.round(close * 100) + '%' });
}
for (const r of rows) console.log(Object.entries(r).map(([k, v]) => `${k}: ${v}`).join(' | '));
