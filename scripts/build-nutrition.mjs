// Validate content/nutrition/ and write build/nutrition_knowledge.json.
//
// The knowledge (items, targets, reference notes) lives in the repo; CI
// uploads the output to the private tracker bucket on deploy, where the
// lambda and /nutrition read it. Output goes to build/, NOT dist/, so it is
// never published to the public site bucket.
//
// Rules mirror the lambda's (infra/lifegrowth/lambda_function.py), so a typo
// fails the build instead of breaking the page.
import fs from 'node:fs';
import path from 'node:path';
import YAML from 'yaml';

const SRC = 'content/nutrition';
const OUT = 'build/nutrition_knowledge.json';
// oxalate_max_mg: optional worst-case oxalate for items whose oxalate varies a
// lot (tofu); the page uses it for the worst-case Ca:Ox.
const NUTRIENTS = ['protein_g', 'calcium_mg', 'sodium_mg', 'potassium_mg', 'oxalate_mg', 'oxalate_max_mg', 'omega3_mg', 'vitamin_c_mg', 'b12_mcg', 'sugar_g', 'added_sugar_g', 'magnesium_mg', 'fiber_g', 'calories_kcal', 'fluid_oz'];
// serving + tip: the short version shown on Today (serving / package
// details, one plain tip); notes: the full reference, shown on My Plan.
const ITEM_KEYS = ['id', 'name', 'kind', 'unit', 'default_servings', 'section', 'order', 'nutrients', 'serving', 'tip', 'notes', 'archived'];
// Targets on values computed from the day's totals rather than logged per item.
const DERIVED = ['ca_ox_ratio'];
const BOUNDS = ['min', 'max', 'min_per_lb', 'max_per_lb'];
// A target can instead give one range per phase; the page uses the one for
// the private profile's phase (maintain | growth).
const PHASES = ['maintain', 'growth'];
// covered_ca_ox (oxalate only): over the max shows as "covered by calcium"
// (gray) instead of red when the day's worst-case Ca:Ox is at least this.
// max_on: the max is checked against another nutrient's total (sugar_g's
// cap applies to added_sugar_g; the total shows green otherwise)
const TARGET_KEYS = [...BOUNDS, ...PHASES, 'covered_ca_ox', 'max_on', 'notes'];

const errors = [];
const fail = (where, msg) => errors.push(`${where}: ${msg}`);
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

const plan = YAML.parse(fs.readFileSync(path.join(SRC, 'plan.yaml'), 'utf8'));
const reference = fs.readFileSync(path.join(SRC, 'reference.md'), 'utf8').trim();

const ids = new Set();
const items = (plan.items || []).map((raw, n) => {
  const where = `items[${n}]${raw?.id ? ` (${raw.id})` : ''}`;
  for (const k of Object.keys(raw || {})) if (!ITEM_KEYS.includes(k)) fail(where, `unknown key "${k}"`);
  const it = {
    id: raw.id, name: raw.name, kind: raw.kind ?? 'food', unit: raw.unit ?? '',
    default_servings: raw.default_servings ?? 1, section: raw.section ?? '', order: raw.order ?? 0, nutrients: raw.nutrients ?? {},
    serving: (raw.serving ?? '').trim(), tip: (raw.tip ?? '').trim(),
    notes: (raw.notes ?? '').trim(), archived: !!raw.archived,
  };
  if (typeof it.id !== 'string' || !/^[a-z0-9][a-z0-9-]{0,63}$/.test(it.id)) fail(where, 'id must be lowercase letters, digits and dashes');
  else if (ids.has(it.id)) fail(where, 'duplicate id');
  ids.add(it.id);
  if (typeof it.name !== 'string' || !it.name.trim() || it.name.length > 80) fail(where, 'name is required (max 80 chars)');
  if (!['food', 'habit'].includes(it.kind)) fail(where, 'kind must be food or habit');
  if (typeof it.unit !== 'string' || it.unit.length > 30) fail(where, 'unit must be text (max 30 chars)');
  if (!isNum(it.default_servings) || it.default_servings < 0 || it.default_servings > 50) fail(where, 'default_servings must be 0-50');
  if (typeof it.section !== 'string' || it.section.length > 30) fail(where, 'section must be text (max 30 chars)');
  if (!Number.isInteger(it.order)) fail(where, 'order must be a whole number');
  if (typeof it.notes !== 'string' || it.notes.length > 4000) fail(where, 'notes must be text (max 4000 chars)');
  if (typeof it.serving !== 'string' || it.serving.length > 80) fail(where, 'serving must be short text (max 80 chars)');
  if (typeof it.tip !== 'string' || it.tip.length > 120) fail(where, 'tip must be one short line (max 120 chars)');
  if (it.kind === 'habit' && Object.keys(it.nutrients).length) fail(where, 'habits have no nutrients');
  for (const [k, v] of Object.entries(it.nutrients)) {
    if (!NUTRIENTS.includes(k)) fail(where, `unknown nutrient "${k}" (use ${NUTRIENTS.join(', ')})`);
    else if (!isNum(v) || v < 0) fail(where, `${k} must be a number ≥ 0`);
  }
  if (it.nutrients.added_sugar_g != null && !(it.nutrients.added_sugar_g <= (it.nutrients.sugar_g ?? 0))) fail(where, 'added_sugar_g must be ≤ sugar_g');
  if (it.nutrients.oxalate_max_mg != null && !(it.nutrients.oxalate_max_mg >= (it.nutrients.oxalate_mg ?? 0))) fail(where, 'oxalate_max_mg must be ≥ oxalate_mg');
  return it;
});

const targets = {};
for (const [k, raw] of Object.entries(plan.targets || {})) {
  const where = `targets.${k}`;
  if (!NUTRIENTS.includes(k) && !DERIVED.includes(k)) { fail(where, 'unknown nutrient'); continue; }
  const t = { notes: (raw?.notes ?? '').trim() };
  for (const key of Object.keys(raw || {})) if (!TARGET_KEYS.includes(key)) fail(where, `unknown key "${key}"`);
  const phased = PHASES.filter((p) => raw?.[p] != null);
  if (phased.length && BOUNDS.some((b) => raw?.[b] != null)) fail(where, `use either ${PHASES.join('/')} ranges or a single range, not both`);
  if (phased.length && phased.length !== PHASES.length) fail(where, `give a range for every phase (${PHASES.join(', ')})`);
  const range = (src, at, out) => {
    if (typeof src !== 'object' || Array.isArray(src)) { fail(at, 'must be a map of bounds'); return out; }
    for (const key of Object.keys(src)) if (!BOUNDS.includes(key)) fail(at, `unknown key "${key}"`);
    for (const b of BOUNDS) {
      if (src[b] == null) continue;
      if (!isNum(src[b]) || src[b] < 0) fail(at, `${b} must be a number ≥ 0`);
      out[b] = src[b];
    }
    if (out.min != null && out.max != null && out.min > out.max) fail(at, 'min is above max');
    if (out.min_per_lb != null && out.max_per_lb != null && out.min_per_lb > out.max_per_lb) fail(at, 'min_per_lb is above max_per_lb');
    if ((out.min != null || out.max != null) && (out.min_per_lb != null || out.max_per_lb != null)) fail(at, 'use either min/max or min_per_lb/max_per_lb, not both');
    return out;
  };
  if (raw?.covered_ca_ox != null) {
    if (k !== 'oxalate_mg') fail(where, 'covered_ca_ox only applies to oxalate_mg');
    else if (!isNum(raw.covered_ca_ox) || raw.covered_ca_ox <= 0) fail(where, 'covered_ca_ox must be a number > 0');
    else t.covered_ca_ox = raw.covered_ca_ox;
  }
  if (raw?.max_on != null) {
    if (!NUTRIENTS.includes(raw.max_on) || raw.max_on === k) fail(where, 'max_on must name another nutrient');
    else if (raw.max == null) fail(where, 'max_on needs a max');
    else t.max_on = raw.max_on;
  }
  if (phased.length) for (const p of phased) t[p] = range(raw[p], `${where}.${p}`, {});
  else { const { notes, ...bounds } = raw || {}; range(Object.fromEntries(Object.entries(bounds).filter(([b]) => BOUNDS.includes(b))), where, t); }
  targets[k] = t;
}

if (reference.length > 50000) fail('reference.md', 'too long (max 50,000 chars)');
if (!items.length) fail('plan.yaml', 'no items');

if (errors.length) {
  console.error(`content/nutrition is invalid:\n  - ${errors.join('\n  - ')}`);
  process.exit(1);
}
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify({ version: 1, items, targets, reference }, null, 2) + '\n');
console.log(`nutrition: ${items.length} items, ${Object.keys(targets).length} targets -> ${OUT}`);
