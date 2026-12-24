// Reach's pictures (#263), as SVG text. No page code and no names from
// anywhere but the caller; the build puts this inside reach.html as
// `ReachViews` (web/pages/reach.html.ts).
//
// The map follows Letter 1 of Letters from the Edge ("an example map of your
// layers"): you're in the middle, and the closer a place is, the louder it
// reaches you. Here the distance is measured: it's how much arrives a day.
//
// A district is { key, name, slot, perDay, places: [{ id, name, perDay,
// choice, busier, near }] }. slot is its color, 0 to 5, or -1 for gray;
// near (1 far to 5 close) is set for a place the person put there by hand.
const DARK = ['#3f97cf', '#c98a12', '#b96fc9', '#1fa57d', '#dd6a45', '#7d8ce8'], DARK_REST = '#a3a7ad';
const LIGHT = ['#1773a8', '#c47f00', '#7a3b8f', '#159a75', '#c9502f', '#4a5fc0'], LIGHT_REST = '#a8a29e';
export const SLOTS = LIGHT.length;
export const colorOf = (slot, dark = false) => (dark ? DARK : LIGHT)[slot] || (dark ? DARK_REST : LIGHT_REST);

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const f1 = (n) => Math.round(n * 10) / 10;
const cut = (s, n) => ([...s].length > n ? [...s].slice(0, n - 1).join('').trimEnd() + '…' : s);
/** "12 a day", "3 a week", "1 a month": a rate in words people use. */
export function rate(perDay) {
    const say = (n, unit) => `${n < 10 ? f1(n) : Math.round(n).toLocaleString()} a ${unit}`;
    return perDay >= 1 ? say(perDay, 'day') : perDay * 7 >= 1 ? say(perDay * 7, 'week') : perDay > 0 ? say(Math.max(0.1, perDay * 30), 'month') : 'nothing';
}

// ---- The map -------------------------------------------------------------------
const W = 400, H = 410, CX = 200, CY = 206, NEAR = 42, FAR = 172;
const LOUDEST = 400, QUIETEST = 0.15;   // a day: the center of the map and its edge, the same for everyone
/** How far from you: tenfold louder is always the same step closer. */
export function distance(perDay) {
    const x = (Math.log10(LOUDEST) - Math.log10(Math.min(LOUDEST, Math.max(QUIETEST, perDay)))) / (Math.log10(LOUDEST) - Math.log10(QUIETEST));
    return NEAR + x * (FAR - NEAR);
}
const RINGS = [[100, '100 a day'], [10, '10 a day'], [1, '1 a day']];
const polar = (a, r) => [f1(CX + Math.cos(a) * r), f1(CY + Math.sin(a) * r)];

export function mapSvg(districts, { perDistrict = 6, title = 'A map of what reaches you' } = {}) {
    const shown = districts.filter((d) => d.places.length).map((d) => ({ ...d, places: d.places.slice(0, perDistrict) }));
    // Districts sit side by side around you, wider when they hold more places.
    const weight = (d) => 1.2 + d.places.length, all = shown.reduce((n, d) => n + weight(d), 0) || 1;
    let turn = -Math.PI / 2 - (shown.length ? (weight(shown[0]) / all) * Math.PI : 0);
    const land = [], roads = [], marks = [], taken = [], labels = [];
    const box = (x, y, text, size, anchor) => { const w = [...text].length * size * 0.56; return { l: anchor === 'end' ? x - w : anchor === 'middle' ? x - w / 2 : x, r: anchor === 'end' ? x : anchor === 'middle' ? x + w / 2 : x + w, t: y - size, b: y + 3 }; };
    const free = (b) => b.l > 4 && b.r < W - 4 && b.t > 4 && b.b < H - 4 && !taken.some((t) => b.l < t.r && b.r > t.l && b.t < t.b && b.b > t.t);
    const put = (spots, text, size, color, weightOf = 400) => {
        for (const [x, y, anchor] of spots) {
            const b = box(x, y, text, size, anchor);
            if (!free(b)) continue;
            taken.push(b);
            labels.push(`<text x="${f1(x)}" y="${f1(y)}" text-anchor="${anchor}" font-size="${size}" font-weight="${weightOf}" fill="${color}">${esc(text)}</text>`);
            return true;
        }
        return false;
    };
    taken.push({ l: CX - 32, r: CX + 32, t: CY - 18, b: CY + 34 });
    const hubs = [], curves = [];
    for (const d of shown) {
        const wide = (weight(d) / all) * Math.PI * 2, mid = turn + wide / 2, c = colorOf(d.slot, true);
        const counted = d.places.some((p) => !p.near);
        const [hx, hy] = polar(mid, counted ? distance(d.perDay) : NEAR + 26);
        hubs.push({ d, hx, hy, mid, wide, c });
        const open = d.places.filter((p) => p.choice !== 'closed').length;
        roads.push(`<path d="M${CX} ${CY}L${hx} ${hy}" class="edge" stroke-width="${f1(roadWidth(d.perDay) + 3)}"/><path d="M${CX} ${CY}L${hx} ${hy}" class="road${open ? '' : ' shut'}" stroke-width="${f1(roadWidth(d.perDay))}"/>`);
        const n = d.places.length, inner = Math.min(wide * 0.82, Math.PI * 1.2);
        // Neighbors alternate louder and quieter, so they land at different distances.
        const order = d.places.map((_, i) => (i % 2 ? n - 1 - (i - 1) / 2 : i / 2));
        d.places.forEach((p, i) => {
            const a = mid + (n === 1 ? 0 : (order[i] / (n - 1) - 0.5) * inner);
            const r = p.near ? NEAR + 20 + ((5 - p.near) / 4) * (FAR - NEAR - 20) : Math.max(distance(p.perDay), n === 1 ? 0 : Math.hypot(hx - CX, hy - CY) + 14);
            const [x, y] = polar(a, r), size = p.near ? 5 : 3 + Math.min(6, Math.sqrt(Math.max(0, p.perDay)) * 0.9), shut = p.choice === 'closed';
            const bend = polar((a + mid) / 2, (r + Math.hypot(hx - CX, hy - CY)) / 2 + 3), line = `M${hx} ${hy}Q${bend[0]} ${bend[1]} ${x} ${y}`;
            curves.push([[hx, hy], bend, [x, y]]);
            roads.push(`<path d="${line}" class="edge" stroke-width="4.5"/><path d="${line}" class="street${shut ? ' shut' : ''}"/>${p.busier && !shut ? `<path d="${line}" class="works"/>` : ''}`);
            land.push(`<circle cx="${x}" cy="${y}" r="30" fill="${c}" fill-opacity=".09"/>`);
            if (p.choice === 'closer' || p.choice === 'farther') {
                const to = polar(a, r + (p.choice === 'closer' ? -1 : 1) * 24), from = polar(a, r + (p.choice === 'closer' ? -1 : 1) * (size + 2));
                marks.push(`<path d="M${from[0]} ${from[1]}L${to[0]} ${to[1]}" class="later" marker-end="url(#reach-later)"/>`);
            }
            const about = `${p.name}, ${p.near ? 'placed by you' : rate(p.perDay)}${p.choice ? ', you chose: ' + CHOICE[p.choice] : ''}`;
            marks.push(`<g class="place" data-place="${esc(p.id)}"><title>${esc(about)}</title><circle cx="${x}" cy="${y}" r="16" fill="transparent"/>` +
                (p.near ? `<rect x="${x - 4.5}" y="${y - 4.5}" width="9" height="9" transform="rotate(45 ${x} ${y})" fill="#2b2d31" stroke="${c}" stroke-width="2"/>`
                    : `<circle cx="${x}" cy="${y}" r="${f1(size)}" fill="${shut ? '#2b2d31' : c}" stroke="${shut ? c : '#16171a'}" stroke-width="1.5"/>`) +
                (shut ? `<path d="M${x - 5} ${y - 5}l10 10m0 -10l-10 10" class="cross"/>` : '') + '</g>');
            taken.push({ l: x - size - 1, r: x + size + 1, t: y - size - 1, b: y + size + 1 });
            p.at = { x, y, r, size, right: Math.cos(a) >= 0 };
        });
        turn += wide;
    }
    // District names first (they matter most), then places, loudest first.
    const onRoad = (b) => hubs.some(({ hx, hy }) => { for (let t = 0; t <= 1; t += 0.05) { const x = CX + (hx - CX) * t, y = CY + (hy - CY) * t; if (x > b.l - 3 && x < b.r + 3 && y > b.t - 3 && y < b.b + 3) return true; } return false; });
    const onStreet = (b) => curves.some(([p, q, r]) => { for (let t = 0; t <= 1; t += 0.1) { const at = (i) => (1 - t) ** 2 * p[i] + 2 * t * (1 - t) * q[i] + t * t * r[i]; if (at(0) > b.l - 2 && at(0) < b.r + 2 && at(1) > b.t - 2 && at(1) < b.b + 2) return true; } return false; });
    for (const { d, hx, hy, mid, wide, c } of hubs) {
        const text = cut(d.name, 22).toUpperCase(), half = [...text].length * 11.5 * 0.34 + 6, spots = [], far = Math.max(...d.places.map((p) => p.at.r));
        for (const r of [far + 26, far + 38, far + 14, 204, 186]) for (const turned of [0, -0.12, 0.12, -0.24, 0.24, -0.36, 0.36, -0.5, 0.5]) {
            const [x, y] = polar(mid + turned * wide, r);
            spots.push([Math.min(W - half, Math.max(half, x)), Math.min(H - 12, Math.max(18, y)), 'middle']);
        }
        put(spots.filter(([x, y]) => !onRoad(box(x, y, text, 13.5, 'middle'))), text, 11.5, c, 700);
        marks.unshift(`<circle cx="${hx}" cy="${hy}" r="3" fill="#eceff1" stroke="#16171a" stroke-width="1.5"/>`);
    }
    for (const p of shown.flatMap((d) => d.places).sort((a, b) => (b.near ? 0 : b.perDay) - (a.near ? 0 : a.perDay))) {
        const { x, y, size, right } = p.at, text = cut(p.name, 15), r = [x + size + 5, y + 4, 'start'], l = [x - size - 5, y + 4, 'end'];
        put([...(right ? [r, l] : [l, r]), [x, y - size - 5, 'middle'], [x, y + size + 13, 'middle']], text, 11, '#dfe3e6');
    }
    const rings = RINGS.map(([v, text]) => {
        const r = distance(v);
        const spot = [-90, -60, -120, -45, -135, 60, 120, 90, -15, -165, 15, 165].map((deg) => polar((deg / 180) * Math.PI, r))
            .find(([x, y]) => { const b = box(x, y + 3, text, 9.5, 'middle'); return free(b) && !onRoad(b) && !onStreet(b); });
        return `<circle cx="${CX}" cy="${CY}" r="${f1(r)}" class="ring"/>${spot ? `<text x="${spot[0]}" y="${spot[1] + 3}" text-anchor="middle" font-size="9.5" class="ringt">${text}</text>` : ''}`;
    }).join('');
    return `<svg class="reach-map" viewBox="0 0 ${W} ${H}" role="group" aria-label="${esc(title)}">` +
        `<defs><marker id="reach-later" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="#4aa3ff"/></marker></defs>` +
        `<rect width="${W}" height="${H}" rx="14" fill="#2b2d31"/>${land.join('')}${rings}${roads.join('')}` +
        `<circle cx="${CX}" cy="${CY}" r="24" class="pulse"/><circle cx="${CX}" cy="${CY}" r="13" fill="#4aa3ff" fill-opacity=".25" stroke="#4aa3ff" stroke-width="1.5"/><circle cx="${CX}" cy="${CY}" r="5" fill="#4aa3ff"/>` +
        `${marks.join('')}<g class="names">${labels.join('')}<text x="${CX}" y="${CY + 27}" text-anchor="middle" font-size="10" font-weight="700" letter-spacing=".06em" fill="#eceff1">YOU, NOW</text></g></svg>`;
}
const roadWidth = (perDay) => 1.5 + Math.min(7, Math.log10(1 + perDay) * 2.6);
export const CHOICE = { closer: 'nearer', farther: 'farther', closed: 'road closed' };
export const MAP_CSS = `.reach-map{display:block;width:100%;height:auto;border-radius:14px;font-family:inherit}
.reach-map .ring{fill:none;stroke:#fff;stroke-opacity:.09}.reach-map .ringt{fill:#c3c8cd;paint-order:stroke;stroke:#2b2d31;stroke-width:3px}
.reach-map .edge{fill:none;stroke:#16171a;stroke-linecap:round}.reach-map .road,.reach-map .street{fill:none;stroke:#9aa0a6;stroke-linecap:round}
.reach-map .street{stroke-width:2}.reach-map .shut{stroke-dasharray:2 6;stroke-opacity:.55}.reach-map .works{fill:none;stroke:#ffb02e;stroke-width:2;stroke-dasharray:5 6}
.reach-map .later{fill:none;stroke:#4aa3ff;stroke-width:2;stroke-dasharray:4 3}.reach-map .cross{stroke:#ffb4a6;stroke-width:2;stroke-linecap:round}
.reach-map .pulse{fill:none;stroke:#4aa3ff;stroke-opacity:.4}.reach-map .place{cursor:pointer}.reach-map .place.on circle:nth-of-type(2),.reach-map .place.on rect{stroke:#fff;stroke-width:2.5}
.reach-map .names text{paint-order:stroke;stroke:#2b2d31;stroke-width:3.5px;stroke-linejoin:round;pointer-events:none}`;

// ---- An ordinary day --------------------------------------------------------------
// One dot for each thing that arrives on an ordinary day, mixed the way they
// arrive. Dots from roads the person closed are hollow.
export function daySvg(districts) {
    const parts = districts.flatMap((d) => {
        const shut = d.places.filter((p) => p.choice === 'closed' && !p.near).reduce((n, p) => n + p.perDay, 0);
        return [{ color: colorOf(d.slot), n: d.perDay - shut }, { color: colorOf(d.slot), n: shut, shut: true }];
    });
    const total = parts.reduce((a, p) => a + p.n, 0), each = Math.max(1, Math.ceil(total / 700));
    const dots = parts.flatMap((p) => Array.from({ length: Math.round(p.n / each) }, () => p));
    let seed = 7;
    for (let i = dots.length - 1; i > 0; i--) { seed = (seed * 16807) % 2147483647; const j = seed % (i + 1); [dots[i], dots[j]] = [dots[j], dots[i]]; }
    const cols = Math.min(35, Math.max(20, Math.ceil(Math.sqrt(dots.length * 1.8)))), step = W / cols, r = step * 0.34, rows = Math.max(1, Math.ceil(dots.length / cols));
    const svg = `<svg viewBox="0 0 ${W} ${f1(rows * step)}" width="100%" role="img" aria-label="${Math.round(total)} things on an ordinary day">` +
        dots.map((p, i) => `<circle cx="${f1((i % cols + 0.5) * step)}" cy="${f1((Math.floor(i / cols) + 0.5) * step)}" r="${f1(p.shut ? r - 0.6 : r)}" ${p.shut ? `fill="none" stroke="${p.color}" stroke-width="1.2" stroke-opacity=".6"` : `fill="${p.color}"`}/>`).join('') + '</svg>';
    return { svg, total, each, left: parts.reduce((a, p) => a + (p.shut ? 0 : p.n), 0) };
}

// ---- Over time ------------------------------------------------------------------------
// bars: [{ label, title, covered, parts: [{ slot, n }] }], one per day, week or
// month. Stretches missing a site's download are hatched, so they don't read as quiet.
export function timeSvg(bars, { tall = 170 } = {}) {
    const max = Math.max(1, ...bars.map((b) => b.parts.reduce((a, p) => a + p.n, 0))), nice = niceTop(max);
    const L = 34, top = 10, base = tall - 22, wide = (W - L - 4) / Math.max(1, bars.length), gap = wide > 6 ? 2 : wide > 3 ? 1 : 0;
    const y = (n) => base - (n / nice) * (base - top), every = Math.ceil(bars.length / 5);
    const grid = [0, nice / 2, nice].map((v) => `<line x1="${L}" x2="${W}" y1="${f1(y(v))}" y2="${f1(y(v))}" stroke="${v ? '#ece6dc' : '#c9bfae'}"/><text x="${L - 6}" y="${f1(y(v) + 4)}" text-anchor="end">${short(v)}</text>`).join('');
    const body = bars.map((b, i) => {
        const x = L + 2 + i * wide, w = Math.max(0.8, Math.min(wide - gap, 24)), at = x + (wide - gap - w) / 2;
        let from = 0;
        const stack = b.parts.filter((p) => p.n).map((p) => { const a = y(from), z = y(from += p.n); return `<rect x="${f1(at)}" y="${f1(z)}" width="${f1(w)}" height="${f1(Math.max(0.5, a - z - (a - z > 4 ? 1 : 0)))}" fill="${colorOf(p.slot)}"/>`; }).join('');
        return (b.covered ? '' : `<rect x="${f1(x)}" y="${top}" width="${f1(wide)}" height="${base - top}" fill="url(#reach-gap)"/>`) + stack +
            (i % every === 0 && x < W - 30 ? `<text x="${f1(x + 1)}" y="${tall - 6}">${esc(b.label)}</text>` : '') +
            `<rect data-bar="${i}" x="${f1(x)}" y="0" width="${f1(wide)}" height="${base}" fill="transparent"><title>${esc(b.title)}</title></rect>`;
    }).join('');
    return `<svg class="reach-time" viewBox="0 0 ${W} ${tall}" width="100%" role="img" aria-label="How much arrived over time" font-size="10.5" fill="#6b625a"><defs><pattern id="reach-gap" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#faf7f2"/><path d="M0 0V6" stroke="#ddd3c3" stroke-width="2"/></pattern></defs>${grid}${body}</svg>`;
}
function niceTop(n) { const p = 10 ** Math.floor(Math.log10(n)); return [1, 2, 4, 5, 10].map((m) => m * p).find((v) => v >= n && v >= 2) || 2; }
const short = (n) => (n >= 1000 ? `${f1(n / 1000)}k` : f1(n));
