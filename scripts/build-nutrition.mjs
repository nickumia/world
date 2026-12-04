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
const NUTRIENTS = ['protein_g', 'calcium_mg', 'sodium_mg', 'potassium_mg', 'oxalate_mg', 'omega3_mg', 'vitamin_c_mg', 'b12_mcg', 'sugar_g', 'magnesium_mg', 'fiber_g', 'calories_kcal', 'fluid_oz'];
const ITEM_KEYS = ['id', 'name', 'kind', 'unit', 'default_servings', 'order', 'nutrients', 'notes', 'archived'];
// Targets on values computed from the day's totals rather than logged per item.
const DERIVED = ['ca_ox_ratio'];
const TARGET_KEYS = ['min', 'max', 'min_per_lb', 'max_per_lb', 'notes'];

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
    default_servings: raw.default_servings ?? 1, order: raw.order ?? 0, nutrients: raw.nutrients ?? {},
    notes: (raw.notes ?? '').trim(), archived: !!raw.archived,
  };
  if (typeof it.id !== 'string' || !/^[a-z0-9][a-z0-9-]{0,63}$/.test(it.id)) fail(where, 'id must be lowercase letters, digits and dashes');
  else if (ids.has(it.id)) fail(where, 'duplicate id');
  ids.add(it.id);
  if (typeof it.name !== 'string' || !it.name.trim() || it.name.length > 80) fail(where, 'name is required (max 80 chars)');
  if (!['food', 'habit'].includes(it.kind)) fail(where, 'kind must be food or habit');
  if (typeof it.unit !== 'string' || it.unit.length > 30) fail(where, 'unit must be text (max 30 chars)');
  if (!isNum(it.default_servings) || it.default_servings < 0 || it.default_servings > 50) fail(where, 'default_servings must be 0-50');
  if (!Number.isInteger(it.order)) fail(where, 'order must be a whole number');
  if (typeof it.notes !== 'string' || it.notes.length > 4000) fail(where, 'notes must be text (max 4000 chars)');
  if (it.kind === 'habit' && Object.keys(it.nutrients).length) fail(where, 'habits have no nutrients');
  for (const [k, v] of Object.entries(it.nutrients)) {
    if (!NUTRIENTS.includes(k)) fail(where, `unknown nutrient "${k}" (use ${NUTRIENTS.join(', ')})`);
    else if (!isNum(v) || v < 0) fail(where, `${k} must be a number ≥ 0`);
  }
  return it;
});

const targets = {};
for (const [k, raw] of Object.entries(plan.targets || {})) {
  const where = `targets.${k}`;
  if (!NUTRIENTS.includes(k) && !DERIVED.includes(k)) { fail(where, 'unknown nutrient'); continue; }
  const t = { notes: (raw?.notes ?? '').trim() };
  for (const key of Object.keys(raw || {})) if (!TARGET_KEYS.includes(key)) fail(where, `unknown key "${key}"`);
  for (const b of ['min', 'max', 'min_per_lb', 'max_per_lb']) {
    if (raw?.[b] == null) continue;
    if (!isNum(raw[b]) || raw[b] < 0) fail(where, `${b} must be a number ≥ 0`);
    t[b] = raw[b];
  }
  if (t.min != null && t.max != null && t.min > t.max) fail(where, 'min is above max');
  if (t.min_per_lb != null && t.max_per_lb != null && t.min_per_lb > t.max_per_lb) fail(where, 'min_per_lb is above max_per_lb');
  if ((t.min != null || t.max != null) && (t.min_per_lb != null || t.max_per_lb != null)) fail(where, 'use either min/max or min_per_lb/max_per_lb, not both');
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
