// Sample data for the guide screenshots: the checklist, talks and energy of Mia,
// Setsuna's guide (named after Mia Townsend, who shows you around the city
// in Need for Speed: Most Wanted), written into a throwaway data folder
// for scripts/dev-api.py. Every date counts from NOW, the clock the
// screenshots run at, so the pictures come out the same on every run. Nothing here is anyone's real data.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

// 10 AM in New York on a Monday. The browser and the talks API both run here.
export const NOW = '2027-03-15T14:00:00Z';
const now = Date.parse(NOW);
const DAY = 864e5;
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, 'Z');
const daysAgo = (n) => iso(now - n * DAY);
const dateIn = (n) => iso(now + n * DAY).slice(0, 10);
const secs = (ms) => Math.floor(ms / 1000);

let n = 0;
const id = () => (++n).toString(16).padStart(12, 'a0');
const item = (name, recurrence, extra = {}) => ({
  id: id(), name, area: '', notes: '', recurrence, since: null, share: [], done: [],
  archived: false, created_at: daysAgo(60), ...extra,
});

const MOVE = 'sp_move';

function checklist() {
  const items = [
    item('Water the plants', { type: 'interval', days: 7 }, { area: 'Home', done: [daysAgo(22), daysAgo(15), daysAgo(8)] }),
    item('Call Grandma', { type: 'interval', days: 14 }, { area: 'People', done: [daysAgo(30), daysAgo(16)],
      share: [{ email: 'leo@example.com', notes: '', history: true }] }),
    item('Test the smoke alarms', { type: 'interval', days: 90 }, { area: 'Home', done: [daysAgo(95)] }),
    item('Renew the passport', { type: 'once', due: dateIn(5), remind_days: 14 }, { area: 'Errands', created_at: daysAgo(20) }),
    item('Return the library books', { type: 'once' }, { area: 'Errands', created_at: daysAgo(2) }),
    item('Book a dentist cleaning', { type: 'once' }, { area: 'Health', status: 'waiting', waiting_on: 'the office to call back', created_at: daysAgo(6) }),
    item('Stretch', { type: 'daily' }, { done: [daysAgo(2), daysAgo(1)] }),
    // Due the 10th and not done yet this month: waits on top in amber.
    item('Pay the water bill', { type: 'monthly', due: 10, lead_days: 7 }, { area: 'Money', done: [daysAgo(33)] }),
    item('Pay the credit card', { type: 'monthly', due: 25, lead_days: 7 }, { area: 'Money', done: [daysAgo(21)] }),
    item('Change the fridge water filter', { type: 'interval', days: 180 }, { area: 'Home', done: [daysAgo(175)],
      notes: 'The filter model is on the inside of the fridge door.' }),
    item('Back up phone photos', { type: 'interval', days: 30 }, { area: 'Tech', done: [daysAgo(42), daysAgo(12)] }),
    item('Take out the recycling', { type: 'interval', days: 7 }, { area: 'Home', done: [daysAgo(7), iso(now - 3600e3)] }),
    // A bigger effort, kept in its own space.
    item('Book the movers', { type: 'once', due: dateIn(7), remind_days: 10 }, { space: MOVE, created_at: daysAgo(9) }),
    item('Measure the bedroom', { type: 'once' }, { space: MOVE, status: 'in_progress', created_at: daysAgo(9) }),
    item('Forward the mail', { type: 'once' }, { space: MOVE, created_at: daysAgo(9) }),
    item('Pack a box a day', { type: 'daily' }, { space: MOVE, done: [daysAgo(1)], created_at: daysAgo(9) }),
  ];
  const spaces = [{ id: MOVE, name: 'Move to the new apartment', description: 'Everything for the April move.',
                    links: [], archived: false, created_at: daysAgo(9) }];
  return { version: 2, items, spaces, contacts: [], share_from: {}, metadata: { created_at: daysAgo(90) } };
}

function talks() {
  const people = [
    ['ana.r@example.com', 'Ana'], ['dev.k@example.com', 'Dev'], ['mira.s@example.com', 'Mira'],
    ['j.okafor@example.com', 'Jide'], ['lena@example.com', 'Lena'], ['tom.b@example.com', 'Tom'],
  ];
  const signups = (k, start) => Object.fromEntries(people.slice(0, k).map(([email, name], i) =>
    [email, { email, name, created_at: secs(start + i * 37 * 60e3) }]));
  const talk = (slug, title, created, closes, count, open = true) => ({
    slug, title, created_at: secs(now - created * DAY), closes_at: secs(now + closes * DAY),
    open, cap: 500, count, host: 'dev',
  });
  return {
    talks: {
      'setsuna-tools-tour-k3m9p': talk('setsuna-tools-tour-k3m9p', 'A tour of the Setsuna tools', 1, 6, 4),
      'a-year-on-the-road-x7q2d': talk('a-year-on-the-road-x7q2d', 'Notes from a year on the road', 40, -33, 6),
    },
    signups: {
      'setsuna-tools-tour-k3m9p': signups(4, now - 20 * 3600e3),
      'a-year-on-the-road-x7q2d': signups(6, now - 40 * DAY + 3600e3),
    },
  };
}

// A month of energy check-ins, three or four a day, rising and falling in a
// loose cycle, with some stretches in flow. The first one is the 0 anchor.
function energy() {
  const checkins = [];
  let total = 0;
  const start = now - 30 * DAY;
  const hours = [8.5, 12.5, 17, 21.5];
  const notes = { 3: 'Long call with an old friend.', 11: 'Slow morning, then a good walk.', 19: 'Deep work on the garden plan.',
                  27: 'Big family dinner.', 40: 'Quiet day off.', 58: 'Wrote for two hours without noticing.' };
  const textures = { 19: 'Like the first warm day of spring.', 58: 'Like reading by a window as a kid.' };
  let seed = 7;   // a fixed seed, so every run draws the same month
  const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
  let k = 0;
  for (let d = 0; d <= 30; d++) {
    for (const [j, h] of hours.entries()) {
      if (d === 30 && h > 10) break;                 // today: one check-in so far
      if ((d * 7 + j) % 5 === 4) continue;           // some check-ins skipped
      const at = new Date(start + d * DAY);
      at.setUTCHours(Math.floor(h) + 5, (h % 1) * 60, 0, 0); // New York hours
      const t = d + j / 4;
      const phase = Math.sin((t / 8.5) * 2 * Math.PI) * (0.7 + 0.3 * Math.sin(t / 5));
      const step = k === 0 ? 0 : Math.max(-2, Math.min(2, Math.round(phase * 1.5 + (rand() - 0.5) * 1.8)));
      total += step;
      const c = { id: 'e' + k.toString(16).padStart(11, '0'), at: iso(+at), step, flow: phase > 0.55 && j === 1,
                  note: notes[k] || '', texture: textures[k] || '', total };
      if (k === 0) c.anchor = true;
      checkins.push(c);
      k++;
    }
  }
  return { version: 1, checkins, total, metadata: { created_at: daysAgo(30) } };
}

// Writes the sample data into dir, laid out the way dev-api.py reads it.
export function writeFixtures(dir) {
  mkdirSync(join(dir, 'users', 'dev'), { recursive: true });
  writeFileSync(join(dir, 'users', 'dev', 'checklist.json'), JSON.stringify(checklist(), null, 1));
  writeFileSync(join(dir, 'email-query.json'), JSON.stringify(talks(), null, 1));
  writeFileSync(join(dir, 'energy_data.json'), JSON.stringify(energy(), null, 1));
}
