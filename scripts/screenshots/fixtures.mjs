// Sample data for the guide screenshots: the checklist, talks, energy, nutrition and fitness of Mia,
// Setsuna's guide (named after Mia Townsend, who shows you around the city
// in Need for Speed: Most Wanted), written into a throwaway data folder
// for scripts/dev-api.py. Every date counts from NOW, the clock the
// screenshots run at, so the pictures come out the same on every run. Nothing here is anyone's real data.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { parse as parseYaml } from 'yaml';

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

// Two weeks of energy check-ins, six to eight a day, shaped like nickumia's
// own first weeks (made up, not her data): a quick climb with lots of flow,
// a slide into a low stretch, then a slow climb back. The first one is the
// 0 anchor. Each step heads for the curve below, with a little noise.
function energy() {
  const shape = [[0, 0], [1, 4], [2.5, 9], [3.2, 12], [4, 8], [5, 5], [5.8, 2], [6.6, -3], [7.4, -6],
                 [8.4, -5], [9.4, -3], [10.2, 0], [11, -1], [12, -1], [13, 1], [13.8, 3], [14, 2]];
  const target = (t) => {
    const k = shape.findIndex(([d]) => d >= t);
    if (k <= 0) return shape[Math.max(k, 0)][1];
    const [[d0, v0], [d1, v1]] = [shape[k - 1], shape[k]];
    return v0 + ((v1 - v0) * (t - d0)) / (d1 - d0);
  };
  let seed = 7;   // a fixed seed, so every run draws the same weeks
  const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
  const notes = { 2: 'Long call with an old friend.', 14: 'Deep work on the garden plan.', 40: 'Big family dinner.',
                  52: 'Slow morning, then a good walk.', 77: 'Quiet day off.', 92: 'Wrote for two hours without noticing.' };
  const textures = { 14: 'Like the first warm day of spring.', 92: 'Like reading by a window as a kid.' };
  const checkins = [];
  const start = now - 14 * DAY;
  let total = 0, k = 0;
  for (let d = 0; d <= 14; d++) {
    const count = 6 + Math.floor(rand() * 3);
    for (let j = 0; j < count; j++) {
      const hour = 8 + (j * 15) / count + rand();          // between 8 AM and 11 PM
      const at = start + d * DAY + (hour + 5) * 3600e3;   // New York hours
      if (at > now - 1800e3) break;                       // nothing after half an hour ago
      const t = d + hour / 24;
      const step = k === 0 ? 0 : Math.max(-2, Math.min(2, Math.round(target(t) - total + (rand() - 0.5) * 1.6)));
      total += step;
      const rising = target(t + 0.3) > target(t);
      const flow = k > 0 && ((rising && total > 0 && rand() < 0.6) || (total >= 9 && rand() < 0.5));
      const c = { id: 'e' + k.toString(16).padStart(11, '0'), at: iso(Math.round(at / 60e3) * 60e3), step, flow,
                  note: notes[k] || '', texture: textures[k] || '', total };
      if (k === 0) c.anchor = true;
      checkins.push(c);
      k++;
    }
  }
  return { version: 1, checkins, total, metadata: { created_at: daysAgo(14) } };
}

// A month of food logs, up to breakfast this morning. Shared foods come from
// content/nutrition/plan.yaml; the my- ones are Mia's own, with round
// made-up numbers. Two days are missing, as they would be.
function nutrition() {
  const plan = parseYaml(readFileSync(new URL('../../content/nutrition/plan.yaml', import.meta.url), 'utf8'));
  const own = (name, unit, section, nutrients) => ({ name, unit, default_servings: 1, section, serving: '', tip: '', notes: '', nutrients });
  const custom = {
    'my-oatmeal': own('Oatmeal with walnuts', 'bowl', 'Breakfast', { protein_g: 11, calcium_mg: 190, sodium_mg: 120, sugar_g: 9, added_sugar_g: 2, fiber_g: 6, calories_kcal: 340 }),
    'my-coffee': own('Coffee', 'cup', 'Breakfast', { sodium_mg: 5, calories_kcal: 2, fluid_oz: 8 }),
    'my-lentil-soup': own('Lentil soup', 'bowl', 'Meals', { protein_g: 18, calcium_mg: 60, sodium_mg: 480, sugar_g: 5, fiber_g: 13, calories_kcal: 290 }),
    'my-veggie-stir-fry': own('Tofu stir-fry', 'plate', 'Meals', { protein_g: 24, calcium_mg: 380, sodium_mg: 620, sugar_g: 7, added_sugar_g: 2, fiber_g: 7, calories_kcal: 430 }),
    'my-bean-tacos': own('Black bean tacos', 'plate', 'Meals', { protein_g: 20, calcium_mg: 260, sodium_mg: 690, sugar_g: 4, fiber_g: 14, calories_kcal: 460 }),
    'my-trail-mix': own('Trail mix', 'handful', 'Snacks', { protein_g: 5, calcium_mg: 30, sodium_mg: 50, sugar_g: 9, added_sugar_g: 4, fiber_g: 2, calories_kcal: 170 }),
  };
  const food = (fid) => custom[fid] || plan.items.find((i) => i.id === fid);
  const days = {};
  const log = (day, hour, fid, servings = 1) => {
    const at = iso(day + hour * 3600e3), date = iso(day).slice(0, 10), f = food(fid);
    const { entries } = days[date] ??= { entries: {}, note: '' };
    const e = entries[fid] ??= { servings: 0, per: { ...f.nutrients }, name: f.name, unit: f.unit, logged_at: at, events: [] };
    e.servings += servings;
    e.events.push({ at, servings });
  };
  const today = now - 10 * 3600e3;   // midnight in New York (NOW is 10 AM there)
  const dinners = ['my-veggie-stir-fry', 'my-bean-tacos', 'my-lentil-soup'];
  for (let d = 29; d >= 0; d--) {
    if (d === 12 || d === 21) continue;
    const day = today - d * DAY;
    log(day, 8, 'my-oatmeal'); log(day, 8, 'my-coffee'); log(day, 8.1, 'blueberries');
    log(day, 9.5, 'water');
    if (d === 0) continue;             // the rest of today is still to come
    log(day, 12.5, dinners[(d + 1) % 3]); log(day, 12.5, 'water', d % 4 ? 2 : 1);
    log(day, 15.5, d % 3 ? 'apple' : 'my-trail-mix'); log(day, 15.5, 'water');
    log(day, 19, dinners[d % 3]); log(day, 19, d % 2 ? 'milk' : 'water');
    if (d % 5 < 2) log(day, 19.1, 'white-cheddar');
  }
  return {
    version: 5, days, profile: { weight_lb: 140 },
    settings: {
      preset: { base: 'woman', goals: [] }, targets: {}, modules: {},
      tracking: { potassium_mg: false, vitamin_c_mg: false, b12_mcg: false, magnesium_mg: false, calories_kcal: false },
      ui: { onboarded: true, order: ['protein_g', 'fiber_g', 'fluid_oz', 'calcium_mg', 'sodium_mg', 'sugar_g'],
            chart: ['protein_g', 'fiber_g', 'calcium_mg', 'fluid_oz'], weight_unit: 'lb', fluid_unit: 'oz' },
    },
    foods: { favorites: [...Object.keys(custom), 'blueberries', 'apple', 'white-cheddar', 'water', 'milk'], custom },
    metadata: { created_at: daysAgo(30) },
  };
}

// Five weeks of sets. The activities and their steps are the lambda's own
// starters, plus pull-ups from its library, so the pictures always show what
// a new person gets.
function fitness() {
  const lambda = new URL('../../infra/lifegrowth', import.meta.url).pathname;
  const { starters, library } = JSON.parse(execFileSync('python3', ['-c', `
import json, sys, types
try:
    import boto3
    import botocore.exceptions
except ImportError:
    sys.modules['boto3'] = types.SimpleNamespace(client=lambda *a, **k: None, resource=lambda *a, **k: None, __version__='local')
    sys.modules['botocore'] = types.ModuleType('botocore')
    sys.modules['botocore.exceptions'] = types.SimpleNamespace(ClientError=Exception)
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import lambda_function as f
sys.stdout = sys.__stdout__
print('\\n' + json.dumps({'starters': f.fitness_starters(), 'library': f.fitness_library()}))
`, lambda], { encoding: 'utf8' }).trim().split('\n').pop());
  const activities = [...starters, library.find((a) => a.id === 'pullup')];
  const sets = [];
  let k = 0;
  // Sets a few minutes apart, `d` days ago at `hour` (NOW is 10 AM).
  const log = (d, hour, activity, step, counts, extra = {}, gap = 2.5) => counts.forEach((c, i) => {
    const a = activities.find((x) => x.id === activity), st = a.steps[step - 1];
    sets.push({ id: `set_${(++k).toString(16).padStart(12, '0')}`, activity, at: iso(now - d * DAY + (hour - 10) * 3600e3 + i * gap * 60e3), n: c,
      ...(st ? { step: st.id, step_name: st.name.split(' / ')[0] } : {}), ...extra });
  });
  log(34, 18, 'pushup', 2, [6], { baseline: 'strength' });
  log(33, 18, 'squat', 2, [20], { baseline: 'endurance' });
  log(26, 11, 'swimming', 0, [60], { secs: 1800 });
  log(20, 18, 'pushup', 2, [8, 8, 8]);
  log(19, 18, 'squat', 2, [8, 8, 8]);
  log(13, 18, 'pushup', 3, [6, 5, 5]);
  log(12, 18, 'pullup', 3, [4, 3]);
  log(9, 20, 'gripper', 2, [12, 11], { side: 'right' });
  log(9, 20.2, 'gripper', 2, [8, 7], { side: 'left' });
  log(6, 18, 'squat', 3, [8, 7, 6]);
  [1, 2, 2, 3].forEach((step, i) => log(4, 19 + i * 4 / 60, 'shadowboxing', step, [180]));
  log(3, 18, 'pullup', 4, [5, 4, 4]);
  log(2, 20, 'gripper', 3, [5, 4], { side: 'right' });
  log(2, 20.2, 'gripper', 2, [10, 9], { side: 'left' });
  log(1, 18, 'pushup', 3, [8, 8, 8]);
  const at = { pushup: { '': 3 }, squat: { '': 3 }, gripper: { left: 2, right: 3 }, pullup: { '': 4 }, shadowboxing: { '': 2 } };
  for (const a of activities) for (const [side, step] of Object.entries(at[a.id] || {})) a.at[side] = a.steps[step - 1].id;
  return { version: 1, activities, sets: sets.sort((a, b) => a.at.localeCompare(b.at)), settings: { group_min: 10, body_lb: 140 }, metadata: { created_at: daysAgo(35) } };
}

// Writes the sample data into dir, laid out the way dev-api.py reads it.
export function writeFixtures(dir) {
  mkdirSync(join(dir, 'users', 'dev'), { recursive: true });
  writeFileSync(join(dir, 'users', 'dev', 'checklist.json'), JSON.stringify(checklist(), null, 1));
  writeFileSync(join(dir, 'users', 'dev', 'nutrition.json'), JSON.stringify(nutrition(), null, 1));
  writeFileSync(join(dir, 'users', 'dev', 'fitness.json'), JSON.stringify(fitness(), null, 1));
  writeFileSync(join(dir, 'email-query.json'), JSON.stringify(talks(), null, 1));
  writeFileSync(join(dir, 'energy_data.json'), JSON.stringify(energy(), null, 1));
}
