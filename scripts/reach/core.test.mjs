// Reach's reading and counting (web/tracker/reach-core.js) against made-up
// downloads whose right answers are known: node --test scripts/reach/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../../web/tracker/reach-core.js';
import * as S from './samples.mjs';
import * as A from './android-sample.mjs';

const file = (content, name) => new File([content], name);
const between = (list, a, b) => list.filter((x) => S.dayOf(x.t) >= a && S.dayOf(x.t) <= b);
const sum = (days) => Object.values(days).reduce((n, row) => n + Object.values(row).reduce((a, b) => a + b, 0), 0);
const sam = S.makePerson('typical'), family = sam.chats[0], ben = sam.chats[3];
const wa = async (text, name = 'WhatsApp Chat with Family.txt', usual = 'mdy') => (await C.readWhatsApp([file(text, name)], usual))[0];

test('Instagram: every view and message, old layout and new, own messages left out', async () => {
    for (const layout of ['old', 'new']) {
        const got = await C.readInstagram([file(S.igZip({ views: sam.views, threads: sam.threads, layout }), 'ig.zip')]);
        const c = C.countDays(got.views);
        assert.equal(c.items, sam.views.length, layout);
        assert.equal(c.sources, new Set(sam.views.map((v) => v.author)).size);
        assert.equal(got.me, sam.me);
        assert.equal(got.unread, 0);
        const m = C.countDays(got.messages, got.me), all = sam.threads.flatMap((t) => t.messages);
        assert.equal(m.items, all.filter((x) => x.from !== sam.me).length);
        assert.equal(m.own, all.filter((x) => x.from === sam.me).length);
    }
});

test('Instagram: the account is found when the label is nested', async () => {
    const row = { timestamp: 1796000000, label_values: [{ title: 'Owner', dict: [{ dict: [{ label: 'Name', value: 'A' }, { label: 'Username', value: 'a.b' }] }] }] };
    const got = await C.readInstagram([file(JSON.stringify([row]), 'posts_viewed.json')]);
    assert.equal(got.views[0].name, '@a.b');
});

test('Instagram: entries it cannot read are reported, not dropped in silence', async () => {
    const got = await C.readInstagram([file(JSON.stringify([{ timestamp: 1796000000, label_values: [{ label: 'Verfasser', value: 'x' }] }]), 'posts_viewed.json')]);
    assert.deepEqual([got.views.length, got.unread], [0, 1]);
});

test('Instagram: people who share a name stay apart, and emoji and accents survive', async () => {
    const t = (folder, title) => ({ title, people: [title, sam.me], folder, messages: [{ t: S.at('2026-12-01'), from: title }] });
    const got = await C.readInstagram([file(S.igZip({ threads: [t('a_1', 'Instagram User'), t('b_2', 'Instagram User'), t('c_3', 'Zoé 🌊')] }), 'ig.zip')]);
    const c = C.countDays(got.messages, got.me);
    assert.equal(c.sources, 3);
    assert.ok(Object.values(c.names).includes('Zoé 🌊'));
});

test('Instagram: HTML and Facebook downloads say what is wrong', async () => {
    const thread = S.igThreadFile({ title: 'Ana', people: ['Ana'], folder: 'ana_1', messages: [{ t: S.at('2026-12-01'), from: 'Ana' }] });
    await assert.rejects(C.readInstagram([file(S.zip({ 'ads/posts_viewed.html': '<html>' }), 'a.zip')]), /JSON/);
    await assert.rejects(C.readInstagram([file(S.zip({ 'your_facebook_activity/messages/inbox/ana_1/message_1.json': thread }), 'a.zip')]), /Facebook/);
});

test('files picked together: overlapping ones count once, parts of one download add up', async () => {
    const zip = (a, b) => file(S.takeoutZip(between(sam.videos, a, b)), 'takeout.zip');
    const want = between(sam.videos, '2026-10-01', '2026-11-30').filter((v) => !v.ad).length;
    for (const [a, b] of [['2026-11-10', '2026-11-01'], ['2026-10-31', '2026-11-01'], ['2026-11-30', '2026-10-01']]) {
        const got = await C.readYouTube([zip('2026-10-01', a), zip(b, '2026-11-30')]);
        assert.equal(got.items.length, want, `${a} / ${b}`);
    }
});

test('YouTube: JSON and HTML agree, ads are skipped, a renamed channel is one source', async () => {
    const want = sam.videos.filter((v) => !v.ad), days = {};
    for (const v of want) days[S.dayOf(v.t)] = (days[S.dayOf(v.t)] || 0) + 1;
    for (const f of [file(S.ytJson(sam.videos), 'watch-history.json'), file(S.ytHtml(sam.videos), 'watch-history.html'), file(S.takeoutZip(sam.videos), 'takeout.zip')]) {
        const got = await C.readYouTube([f]), c = C.countDays(got.items);
        assert.deepEqual(Object.fromEntries(Object.entries(c.days).sort().map(([d, r]) => [d, sum({ r })])), days, f.name);
        assert.equal(c.sources, new Set(want.map((v) => (v.removed ? '-' : v.channel))).size);
    }
    const url = 'https://www.youtube.com/channel/UC1', two = [{ t: S.at('2026-12-01'), channel: 'Old', url }, { t: S.at('2026-12-02'), channel: 'New', url }];
    const c = C.countDays((await C.readYouTube([file(S.ytJson(two), 'watch-history.json')])).items);
    assert.deepEqual(Object.values(c.names), ['New']);
});

test('YouTube: a Takeout in another language, and one with no history', async () => {
    const name = 'Takeout/YouTube und YouTube Music/Verlauf/';
    const got = await C.readYouTube([file(S.zip({ [name + 'Suchverlauf.json']: '[{"titleUrl":"https://www.youtube.com/results?search_query=x"}]', [name + 'Wiedergabeverlauf.json']: S.ytJson(sam.videos) }), 't.zip')]);
    assert.equal(got.items.length, sam.videos.filter((v) => !v.ad).length);
    await assert.rejects(C.readYouTube([file(S.zip({ 'Takeout/archive_browser.html': '<html>' }), 't.zip')]), /watch history/);
    await assert.rejects(C.readYouTube([file('[{"time":', 'watch-history.json')]), /damaged/);
});

test('zip files: stored, zip64, with a comment, and cut short', async () => {
    for (const opts of [{ store: true }, { zip64: true }, { comment: 'hello' }, { zip64: true, comment: 'x' }]) {
        assert.equal((await C.readYouTube([file(S.takeoutZip(sam.videos, opts), 't.zip')])).items.length, sam.videos.filter((v) => !v.ad).length, JSON.stringify(opts));
    }
    await assert.rejects(C.readYouTube([file(S.takeoutZip(sam.videos).subarray(0, 900), 't.zip')]), /complete zip/);
});

test('WhatsApp: the same chat reads the same from any phone and date style', async () => {
    const want = family.messages.filter((m) => m.from !== sam.me).length;
    const styles = [{}, { phone: 'iphone' }, { order: 'dmy', clock: 24 }, { order: 'dmy', clock: 24, sep: '.' }, { order: 'ymd', clock: 24, sep: '-' }, { phone: 'iphone', order: 'dmy', clock: 24, year: 4 }];
    let days;
    for (const style of styles) {
        const chat = await wa(S.waText(family.messages, style));
        const c = C.countDays(C.chatItems(chat), sam.me);
        assert.equal(c.items, want, JSON.stringify(style));
        assert.equal(chat.sure, true);
        assert.deepEqual(c.days, (days ||= c.days), JSON.stringify(style));
    }
});

test('WhatsApp: one line in the styles of other languages', async () => {
    for (const line of ['2026. 12. 20. 오후 7:38, Ana : hi', '2026/12/20 19:38 - Ana: hi', '20.12.26, 19:38 - Ana: hi', '20/12/2026 7:38 p. m. - Ana: hi',
        '[20.12.26, 19:38:12] Ana: hi', '٢٠/١٢/٢٠٢٦، ٧:٣٨ م - Ana: hi', '२०/१२/२६, ७:३८ pm - Ana: hi', '20/12/26 à 19:38 - Ana: hi', '12/20/26, 19:38 - Ana: ']) {
        const [it] = C.chatItems(await wa(line + '\n'));
        assert.deepEqual([it.day, it.from], ['2026-12-20', 'Ana'], line);
    }
});

test('WhatsApp: when both date orders fit it says so, and uses the usual one here', async () => {
    const early = between(family.messages, '2026-12-01', '2026-12-09'), text = S.waText(early, { order: 'dmy', clock: 24 });
    const us = await wa(text, 'a.txt', 'mdy'), uk = await wa(text, 'a.txt', 'dmy');
    assert.deepEqual([us.sure, uk.sure, uk.order], [false, false, 'dmy']);
    assert.deepEqual(C.countDays(C.chatItems(uk)).to, '2026-12-09');
    assert.equal(C.countDays(C.chatItems({ ...us, order: 'dmy' })).to, '2026-12-09');   // the page's switch
    // Month-first would put these in the future, so there is nothing to ask.
    const rows = [[2, 11, 26], [3, 11, 26]].map((n) => ({ n }));
    assert.deepEqual(C.dateOrder(rows, 'dmy', '2026-10-01'), { order: 'mdy', sure: true });
    assert.equal(C.usualOrder('en-US'), 'mdy');
    assert.equal(C.usualOrder('en-GB'), 'dmy');
});

test('WhatsApp: notices are not messages, pasted dates and multi-line text do not break it', async () => {
    const t = S.at('2026-12-01');
    const text = S.waText([{ t, notice: 'Ana changed the group name from "Trip" to "Trip: Hawaii"' }, { t, notice: 'You added Ben' }, { t, from: 'Ana', text: 'two\nlines: here' }, { t, from: 'Ben' }]);
    const chat = await wa(text);
    assert.deepEqual(chat.people.map((p) => p.name).sort(), ['Ana', 'Ben']);
    const iphone = await wa(S.waText([{ t, from: 'Family', text: '\u200eMessages and calls are end-to-end encrypted.' }, { t, from: 'Ana' }, { t, from: 'Ben' }], { phone: 'iphone' }));
    assert.equal(iphone.rows.length, 2);
    await assert.rejects(wa('just some notes\n'), /doesn't look like/);
});

test('WhatsApp: a second download of a chat keeps its name', () => {
    assert.equal(C.waChatName('WhatsApp Chat with Mom (1).txt'), 'Mom');
    assert.equal(C.waChatName('WhatsApp Chat - Mom.zip'), 'Mom');
    assert.equal(C.waChatName('_chat.txt'), '');
});

test('which one is you: from several chats, from one named after the other person, or unknown', async () => {
    const chats = await C.readWhatsApp(sam.chats.map((c) => file(S.waText(c.messages), `WhatsApp Chat with ${c.name}.txt`)), 'mdy');
    assert.equal(C.guessMe(C.chatsForGuess(chats)), sam.me);
    assert.equal(C.guessMe(C.chatsForGuess(chats.slice(3))), sam.me);          // just Ben's
    assert.equal(C.guessMe(C.chatsForGuess(chats.slice(0, 1))), null);         // one group: ask
    assert.equal(C.guessMe(C.chatsForGuess(chats.slice(0, 1)), sam.me), sam.me);
    assert.equal(C.countDays(C.chatItems(chats[3]), sam.me).items, ben.messages.filter((m) => m.from !== sam.me).length);
});

test('a ten-year history goes in pieces that add up to all of it', async () => {
    const long = S.person(9, { from: '2017-01-01', to: '2026-12-20', yt: { perDay: 3, channels: 300 } });
    const c = C.countDays((await C.readYouTube([file(S.takeoutZip(long.videos), 't.zip')])).items), parts = C.splitSpan(c);
    assert.equal(parts.length, 5);
    assert.ok(parts.every((p) => C.daysBetween(p.from, p.to) < C.MAX_SPAN));
    parts.slice(1).forEach((p, i) => assert.equal(p.from, C.addDays(parts[i].to, 1)));
    assert.equal(parts.reduce((n, p) => n + sum(p.days), 0), c.items);
});

const doc = { sources: {
    youtube: { ids: ['a', 'b'], days: { '2026-12-01': [0, 10], '2026-12-30': [0, 10, 1, 40] }, imports: [{ from: '2026-12-01', to: '2026-12-30' }] },
    instagram: { ids: ['c'], days: { '2026-12-29': [0, 100], '2026-12-30': [0, 100] }, imports: [{ from: '2026-12-29', to: '2026-12-30' }, { from: '2026-01-01', to: '2026-01-02' }] } } };

test('a site covering 2 of 30 days is not averaged over all 30', () => {
    const data = C.openDoc(doc), w = C.windowOf(data, 30), m = C.measure(data, w);
    assert.deepEqual([w.from, w.to, w.days], ['2026-12-01', '2026-12-30', 30]);
    assert.equal(m.site.instagram.perDay, 100);   // not 6.7
    assert.equal(m.site.youtube.perDay, 2);
    assert.deepEqual([m.total, m.breadth, m.perDay], [260, 3, 102]);
    assert.equal(m.gapMin, 960 / (100 + 30));
    assert.equal(C.windowOf(C.openDoc({}), 30), null);
});

test('covered days: ranges join when they touch, WhatsApp runs first to last', () => {
    const log = [{ from: '2026-02-01', to: '2026-02-10' }, { from: '2026-01-01', to: '2026-01-31' }, { from: '2026-05-01', to: '2026-05-02' }];
    assert.deepEqual(C.spansOf(log), [['2026-01-01', '2026-02-10'], ['2026-05-01', '2026-05-02']]);
    assert.deepEqual(C.spansOf(log, true), [['2026-01-01', '2026-05-02']]);
});

test('checking back on a choice needs a week on each side', () => {
    const days = {};
    for (let d = '2026-11-01'; d <= '2026-12-20'; d = C.addDays(d, 1)) days[d] = { a: d < '2026-12-01' ? 20 : 5 };
    const data = { youtube: { days, spans: [['2026-11-01', '2026-12-20']] } };
    assert.deepEqual(C.sinceThen(data, 'youtube', ['a'], '2026-12-01'), { before: 20, after: 5 });
    assert.equal(C.sinceThen(data, 'youtube', ['a'], '2026-12-17'), null);
    assert.equal(C.sinceThen(data, 'youtube', ['a'], '2026-12-20'), null);
});

// ---- Android screen time (UsageDirectPlus exports) -----------------------------------
const sumRows = (days) => Object.fromEntries(Object.entries(days).map(([d, row]) => [d, { ...row }]));

test('Android: minutes and opens per app per day, home screen and hidden apps left out', async () => {
    const s = await A.usageExport();
    const got = await C.readAndroidUsage([file(s.bytes, s.name)]);
    assert.deepEqual(sumRows(got.minutes.days), s.want.minutes);
    assert.deepEqual(sumRows(got.opens.days), s.want.opens);
    assert.equal(got.hidden, 1);
    assert.equal(got.noOpens, false);
    for (const p of Object.keys(got.minutes.names)) assert.ok(!/launcher|hidden/.test(p), p);
    assert.equal(got.minutes.names['com.instagram.android'], 'Instagram');
    assert.equal(got.minutes.names['org.example.notes'], 'org.example.notes');
    assert.ok(!JSON.stringify(got).includes(A.SECRET_SITE));
});

test('Android: a compressed export, or one inside a zip, reads the same', async () => {
    const plain = await A.usageExport({ days: 5 }), gz = await A.usageExport({ days: 5, gzip: true });
    const want = await C.readAndroidUsage([file(plain.bytes, plain.name)]);
    assert.deepEqual(await C.readAndroidUsage([file(gz.bytes, gz.name)]), want);
    assert.deepEqual(await C.readAndroidUsage([file(S.zip({ 'export/usageDirectPlus.sqlite3': plain.bytes }), 'export.zip')]), want);
});

test('Android: two exports picked together keep the fuller copy of each day', async () => {
    const old = await A.usageExport({ days: 10 }), now = await A.usageExport({ days: 20 });
    const one = await C.readAndroidUsage([file(now.bytes, 'b.sqlite3')]);
    const both = await C.readAndroidUsage([file(old.bytes, 'a.sqlite3'), file(now.bytes, 'b.sqlite3')]);
    assert.deepEqual(both.minutes.days, one.minutes.days);
    assert.deepEqual(both.opens.days, one.opens.days);
});

test('Android: an export from before the app logged each visit gives minutes only', async () => {
    const s = await A.usageExport({ days: 4, intervals: false });
    const got = await C.readAndroidUsage([file(s.bytes, s.name)]);
    assert.deepEqual(sumRows(got.minutes.days), s.want.minutes);
    assert.deepEqual([got.noOpens, got.opens.items, got.opens.from], [true, 0, null]);
});

test('Android: files that are not an export say what is wrong', async () => {
    const s = await A.usageExport({ days: 3 });
    await assert.rejects(C.readAndroidUsage([file('hello', 'notes.txt')]), /isn't a database/);
    await assert.rejects(C.readAndroidUsage([file(s.bytes.subarray(0, 3000), 'cut.sqlite3')]), /cut short or damaged/);
    const other = await A.oneTable('CREATE TABLE t (a TEXT)', [{ a: 'x' }]);
    await assert.rejects(C.readAndroidUsage([file(other, 'other.sqlite3')]), /isn't a UsageDirectPlus export/);
});

test('SQLite reader: long text over several pages, every kind of value, UTF-16, rowid keys', async () => {
    const long = 'é'.repeat(9000) + 'end';
    const rows = [{ id: null, n: -129, big: 2 ** 40 + 3, f: 1.5, b: Buffer.from([1, 2, 3]), s: long }, { id: 7, n: 0, big: -(2 ** 47), f: -0.25, b: null, s: 'short' }];
    for (const encoding of ['UTF-8', 'UTF-16le', 'UTF-16be']) {
        const bytes = await A.oneTable('CREATE TABLE "t" (id INTEGER PRIMARY KEY, n INTEGER, big INTEGER, f REAL, b BLOB, s TEXT, CONSTRAINT x UNIQUE (n))', rows, { encoding });
        const got = C.sqliteTables(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength))('t');
        assert.equal(got.length, 2, encoding);
        assert.deepEqual({ ...got[0], b: [...got[0].b] }, { id: 1, n: -129, big: 2 ** 40 + 3, f: 1.5, b: [1, 2, 3], s: long });
        assert.deepEqual(got[1], { id: 7, n: 0, big: -(2 ** 47), f: -0.25, b: null, s: 'short' });
    }
});

test('SQLite reader: a deep table of small pages reads every row once', async () => {
    const rows = Array.from({ length: 20000 }, (_, i) => ({ a: i, b: 'row ' + i }));
    const bytes = await A.oneTable('CREATE TABLE t (a INTEGER, b TEXT)', rows, { pageSize: 512 });
    const got = C.sqliteTables(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength))('t');
    assert.equal(got.length, rows.length);
    assert.equal(new Set(got.map((r) => r.a)).size, rows.length);
    assert.equal(got.find((r) => r.a === 12345).b, 'row 12345');
});

test('Android: time on the phone is averaged over the days it covers and kept out of the four measures', () => {
    const phoneDoc = { sources: { ...doc.sources,
        android_minutes: { ids: ['m1', 'm2'], days: { '2026-12-29': [0, 60, 1, 30], '2026-12-30': [0, 120] }, imports: [{ from: '2026-12-29', to: '2026-12-30' }] },
        android_opens: { ids: ['o1'], days: { '2026-12-29': [0, 10], '2026-12-30': [0, 30] }, imports: [{ from: '2026-12-29', to: '2026-12-30' }] } } };
    const data = C.openDoc(phoneDoc), w = C.windowOf(data, 30);
    assert.deepEqual(C.measure(data, w), C.measure(C.openDoc(doc), w));
    const names = { m1: 'Instagram', o1: 'Instagram', m2: 'Notes' };
    const t = C.phoneTime(data, w, (id) => names[id]);
    assert.deepEqual([t.minutes, t.opens, t.covered.minutes], [105, 20, 2]);
    assert.deepEqual(t.apps.get('Instagram'), { app: 'Instagram', ids: ['m1', 'o1'], minutes: 90, opens: 20 });
    assert.equal(t.apps.get('Notes').minutes, 15);
});
