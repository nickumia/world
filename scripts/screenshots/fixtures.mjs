// Sample data for the guide screenshots: the checklist and talks of Mia,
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

// Writes the sample data into dir, laid out the way dev-api.py reads it.
export function writeFixtures(dir) {
  mkdirSync(join(dir, 'users', 'dev'), { recursive: true });
  writeFileSync(join(dir, 'users', 'dev', 'checklist.json'), JSON.stringify(checklist(), null, 1));
  writeFileSync(join(dir, 'email-query.json'), JSON.stringify(talks(), null, 1));
}
