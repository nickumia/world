// A made-up UsageDirectPlus export for Reach (#263): the same SQLite file the
// app saves, built with Node's own SQLite from invented, seeded usage, so the
// right answer is known. The tables Reach must never read (browser sites,
// screen unlocks) are filled too, to show they stay unread.
//
// Nobody here is real, and no real export is ever put in this repo.
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';
import { random, at, addDays, dayOf } from './samples.mjs';

const MIN = 60000;
// Schema version 9, as UsageDirectPlus's HistoryDatabase.kt makes it.
const SCHEMA = [
    'CREATE TABLE android_metadata (locale TEXT)',
    'CREATE TABLE `apps` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `applicationId` TEXT NOT NULL)',
    'CREATE UNIQUE INDEX `index_apps_applicationId` ON `apps` (`applicationId`)',
    'CREATE TABLE `usageStats` (`day` INTEGER NOT NULL, `timeUsed` INTEGER NOT NULL, `appId` INTEGER NOT NULL, PRIMARY KEY(`day`, `appId`))',
    'ALTER TABLE usageStats ADD COLUMN `hidden` INTEGER NOT NULL DEFAULT(0)',   // added later in the app's life: older rows stop short
    'CREATE TABLE `usageIntervals` (`beginTime` INTEGER NOT NULL, `endTime` INTEGER NOT NULL, `appId` INTEGER NOT NULL, PRIMARY KEY(`beginTime`, `appId`))',
    'CREATE INDEX `index_usageIntervals_appId` ON `usageIntervals` (`appId`)',
    'CREATE TABLE `screenEvents` (`timestamp` INTEGER NOT NULL, `eventType` INTEGER NOT NULL, PRIMARY KEY(`timestamp`))',
    'CREATE TABLE `hostnames` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `hostname` TEXT NOT NULL)',
    'CREATE TABLE `browserTabSessions` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `appId` INTEGER NOT NULL, `hostnameId` INTEGER NOT NULL, `openedAt` INTEGER NOT NULL, `closedAt` INTEGER, `privacyMode` INTEGER NOT NULL, `urlConfidence` INTEGER NOT NULL, `closeReason` INTEGER)',
    'CREATE TABLE room_master_table (id INTEGER PRIMARY KEY,identity_hash TEXT)',
];
export const APPS = ['com.instagram.android', 'com.google.android.youtube', 'com.whatsapp', 'com.android.chrome', 'org.example.notes',
    'com.google.android.apps.nexuslauncher', 'com.example.hidden'];
export const SECRET_SITE = 'never-read.example';

/** Builds the file and the right answers. Days are this machine's local days. */
export async function usageExport({ seed = 7, from = '2026-11-20', days = 30, pageSize = 1024, gzip = false, intervals = true } = {}) {
    const { DatabaseSync } = await import('node:sqlite');
    const r = random(seed), dir = mkdtempSync(join(tmpdir(), 'reach-android-')), path = join(dir, 'usageDirectPlus.sqlite3');
    const db = new DatabaseSync(path);
    db.exec(`PRAGMA page_size = ${pageSize}`);
    for (const sql of SCHEMA) if (intervals || !/usageIntervals/.test(sql)) db.exec(sql);
    const addApp = db.prepare('INSERT INTO apps (applicationId) VALUES (?)');
    const ids = Object.fromEntries(APPS.map((p) => [p, Number(addApp.run(p).lastInsertRowid)]));
    const stat = db.prepare('INSERT INTO usageStats (day, timeUsed, appId, hidden) VALUES (?, ?, ?, ?)');
    const span = intervals && db.prepare('INSERT INTO usageIntervals (beginTime, endTime, appId) VALUES (?, ?, ?)');
    db.prepare('INSERT INTO hostnames (hostname) VALUES (?)').run(SECRET_SITE);
    db.prepare('INSERT INTO browserTabSessions (appId, hostnameId, openedAt, closedAt, privacyMode, urlConfidence, closeReason) VALUES (?, 1, ?, NULL, 0, 1, NULL)').run(ids['com.android.chrome'], +at(from));

    const want = { minutes: {}, opens: {} };   // day -> { package: n }, apps Reach should count
    const counted = (p) => !/launcher|hidden/.test(p);
    db.exec('BEGIN');
    for (let i = 0; i < days; i++) {
        const day = addDays(from, i), epoch = Math.round(Date.UTC(...day.split('-').map((n, j) => (j === 1 ? n - 1 : +n))) / 86400000);
        for (const p of APPS) {
            const visits = r.poisson(p.includes('instagram') ? 25 : p.includes('launcher') ? 60 : 6);
            let t = +at(day, 7), ms = 0, opens = 0;
            for (let v = 0; v < visits; v++) {
                t += r.int(5, 40) * MIN;
                if (dayOf(t) !== day) break;
                // One visit can be a few stretches on screen a moment apart (moving between the app's screens).
                const parts = r.int(1, 3);
                for (let k = 0; k < parts; k++) {
                    const len = r.int(20, 600) * 1000;
                    if (intervals) span.run(t, t + len, ids[p]);
                    ms += len; t += len + (k < parts - 1 ? r.int(0, 5) * 1000 : 0);
                }
                opens++;
            }
            if (!ms) continue;
            stat.run(epoch, ms, ids[p], p.includes('hidden') ? 1 : 0);
            if (!counted(p)) continue;
            const m = Math.round(ms / MIN);
            if (m) (want.minutes[day] ||= {})[p] = m;
            if (opens) (want.opens[day] ||= {})[p] = opens;
        }
    }
    db.exec('COMMIT');
    db.close();
    let bytes = readFileSync(path);
    rmSync(dir, { recursive: true, force: true });
    if (gzip) bytes = gzipSync(bytes);
    return { bytes, want, name: 'usageDirectPlus.sqlite3' + (gzip ? '.gz' : '') };
}

/** A database file with one table of the given rows, to test the reader on its own. */
export async function oneTable(create, rows, { pageSize = 1024, encoding = 'UTF-8' } = {}) {
    const { DatabaseSync } = await import('node:sqlite');
    const dir = mkdtempSync(join(tmpdir(), 'reach-sqlite-')), path = join(dir, 't.sqlite3'), db = new DatabaseSync(path);
    db.exec(`PRAGMA page_size = ${pageSize}; PRAGMA encoding = '${encoding}';`);
    db.exec(create);
    const cols = rows.length ? Object.keys(rows[0]) : [];
    const put = cols.length && db.prepare(`INSERT INTO t (${cols.join(', ')}) VALUES (${cols.map(() => '?').join(', ')})`);
    db.exec('BEGIN');
    for (const row of rows) put.run(...cols.map((c) => row[c]));
    db.exec('COMMIT');
    db.close();
    const bytes = readFileSync(path);
    rmSync(dir, { recursive: true, force: true });
    return bytes;
}
