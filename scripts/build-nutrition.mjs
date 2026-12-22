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
const NUTRIENTS = ['protein_g', 'calcium_mg', 'sodium_mg', 'potassium_mg', 'oxalate_mg', 'oxalate_max_mg', 'omega3_mg', 'vitamin_c_mg', 'b12_mcg', 'sugar_g', 'added_sugar_g', 'magnesium_mg', 'fiber_g', 'fat_g', 'saturated_fat_g', 'unsaturated_fat_g', 'trans_fat_g', 'calories_kcal', 'fluid_oz'];
// serving + tip: the short version shown on Today (serving / package
// details, one plain tip); notes: the full reference, shown on My Plan.
// unknown: nutrients there's no number for (shown as "no data", not 0),
// such as the kinds of fat when only the total is known.
const ITEM_KEYS = ['id', 'name', 'kind', 'unit', 'default_servings', 'section', 'order', 'nutrients', 'unknown', 'serving', 'tip', 'notes', 'archived', 'group', 'tags'];
// Targets on values computed from the day's totals rather than logged per item.
const DERIVED = ['ca_ox_ratio'];
const BOUNDS = ['min', 'max', 'min_per_lb', 'max_per_lb'];
const ABS = ['min', 'max'], PER_LB = ['min_per_lb', 'max_per_lb'];
// covered_ca_ox (oxalate only): over the max shows as "covered by calcium"
// (gray) instead of red when the day's worst-case Ca:Ox is at least this.
// max_on: the max is checked against another nutrient's total (sugar_g's
// cap applies to added_sugar_g; the total shows green otherwise)
const TARGET_KEYS = [...BOUNDS, 'covered_ca_ox', 'max_on', 'notes'];
// What a person can track: everything logged per item except the parts that
// only refine another number (oxalate_max_mg, added_sugar_g).
const TRACKABLE = NUTRIENTS.filter((k) => !['oxalate_max_mg', 'added_sugar_g'].includes(k));
const NAME_RE = /^[a-z][a-z0-9_]{0,31}$/;

const errors = [];
const fail = (where, msg) => errors.push(`${where}: ${msg}`);
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

const plan = YAML.parse(fs.readFileSync(path.join(SRC, 'plan.yaml'), 'utf8'));
// Notes (#193): knowledge.md is general (everyone); module-<name>.md shows
// while that module is on; reference.md is the owner's own.
const knowledge = fs.readFileSync(path.join(SRC, 'knowledge.md'), 'utf8').trim();
const reference = fs.readFileSync(path.join(SRC, 'reference.md'), 'utf8').trim();

// Everyday foods and home-cooked dishes, by group (dishes.yaml), with the
// nutrients that build-dishes.mjs worked out (dishes.json). A dish is tagged
// with its main ingredients (5% of its weight or more, seasonings aside), so
// searching chicken finds what's made with it.
const SEASONINGS = /^(oil|salt|sugar|brown sugar|vinegar|garlic|onion|ginger|soy sauce|fish sauce|calamansi|cornstarch|wrapper|flour|food$)/;
const madeWith = (ingredients) => {
  const parts = Object.entries(ingredients || {}), weight = parts.reduce((t, [, [, g]]) => t + g, 0);
  return parts.filter(([name, [, g]]) => g >= weight * 0.05 && !SEASONINGS.test(name)).map(([name]) => name.replace(/\b(with skin|cooked|dry|as)\b|[(),]/g, ' '));
};
const dishes = YAML.parse(fs.readFileSync(path.join(SRC, 'dishes.yaml'), 'utf8'));
const worked = JSON.parse(fs.readFileSync(path.join(SRC, 'dishes.json'), 'utf8'));
const dishItems = Object.entries(dishes).flatMap(([group, list]) => list.map(({ makes, ingredients, fluid_oz, tags, ...item }, n) => {
  const w = worked[item.id];
  if (w?.recipe !== JSON.stringify([makes, fluid_oz ?? 0, ingredients])) fail(`dishes.yaml (${item.id})`, 'recipe changed: run scripts/build-dishes.mjs');
  return { ...item, group, tags: [tags, ...madeWith(ingredients)].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim(), order: 1000 + n, nutrients: w?.nutrients ?? {}, unknown: w?.unknown ?? [] };
}));

const ids = new Set();
const items = [...(plan.items || []), ...dishItems].map((raw, n) => {
  const where = `items[${n}]${raw?.id ? ` (${raw.id})` : ''}`;
  for (const k of Object.keys(raw || {})) if (!ITEM_KEYS.includes(k)) fail(where, `unknown key "${k}"`);
  const it = {
    id: raw.id, name: raw.name, kind: raw.kind ?? 'food', unit: raw.unit ?? '',
    default_servings: raw.default_servings ?? 1, section: raw.section ?? '', order: raw.order ?? 0, nutrients: raw.nutrients ?? {},
    serving: (raw.serving ?? '').trim(), tip: (raw.tip ?? '').trim(),
    notes: (raw.notes ?? '').trim(), archived: !!raw.archived,
    ...(raw.unknown != null ? { unknown: raw.unknown } : {}),
    ...(raw.group != null ? { group: raw.group } : {}),
    ...(raw.tags ? { tags: raw.tags } : {}),
  };
  if (it.unknown != null && (!Array.isArray(it.unknown) || it.unknown.some((k) => !NUTRIENTS.includes(k) || k in (it.nutrients || {})))) {
    fail(where, 'unknown must list nutrients that the item gives no number for');
  }
  if (typeof it.id !== 'string' || !/^[a-z0-9][a-z0-9-]{0,63}$/.test(it.id)) fail(where, 'id must be lowercase letters, digits and dashes');
  else if (/^(my|fdc)-/.test(it.id)) fail(where, 'ids starting my- or fdc- are for people\'s own and USDA foods');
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
  if (it.group != null && (typeof it.group !== 'string' || !it.group.trim() || it.group.length > 30)) fail(where, 'group must be text (max 30 chars)');
  if (it.tags != null && (typeof it.tags !== 'string' || it.tags.length > 300)) fail(where, 'tags must be words (max 300 chars)');
  if (it.kind === 'habit' && Object.keys(it.nutrients).length) fail(where, 'habits have no nutrients');
  for (const [k, v] of Object.entries(it.nutrients)) {
    if (!NUTRIENTS.includes(k)) fail(where, `unknown nutrient "${k}" (use ${NUTRIENTS.join(', ')})`);
    else if (!isNum(v) || v < 0) fail(where, `${k} must be a number ≥ 0`);
  }
  if (it.nutrients.added_sugar_g != null && !(it.nutrients.added_sugar_g <= (it.nutrients.sugar_g ?? 0))) fail(where, 'added_sugar_g must be ≤ sugar_g');
  if (it.nutrients.oxalate_max_mg != null && !(it.nutrients.oxalate_max_mg >= (it.nutrients.oxalate_mg ?? 0))) fail(where, 'oxalate_max_mg must be ≥ oxalate_mg');
  // Each kind of fat is part of the total (labels round, so allow 1 g).
  for (const k of ['saturated_fat_g', 'unsaturated_fat_g', 'trans_fat_g']) {
    if (it.nutrients[k] != null && it.nutrients.fat_g != null && it.nutrients[k] > it.nutrients.fat_g + 1) fail(where, `${k} must be ≤ fat_g`);
  }
  return it;
});

// One layer of targets. The general layer (layer=false) is complete; later
// layers (bases, modules, goals) only change what they name, and may use null
// to remove a bound. Absolute (min/max) and per-lb bounds can't be mixed in
// one entry: a layer giving one kind replaces the other when applied.
function parseTargets(raw, where, layer) {
  const out = {};
  if (raw == null) return out;
  if (typeof raw !== 'object' || Array.isArray(raw)) { fail(where, 'must be a map of nutrients'); return out; }
  for (const [k, t] of Object.entries(raw)) {
    const at = `${where}.${k}`;
    if (!TRACKABLE.includes(k) && !DERIVED.includes(k)) { fail(at, 'unknown nutrient'); continue; }
    if (t == null || typeof t !== 'object' || Array.isArray(t)) { fail(at, 'must be a map'); continue; }
    const o = {};
    for (const key of Object.keys(t)) if (!TARGET_KEYS.includes(key)) fail(at, `unknown key "${key}"`);
    for (const b of BOUNDS) {
      if (!(b in t)) continue;
      if (t[b] === null && layer) { o[b] = null; continue; }
      if (!isNum(t[b]) || t[b] < 0) fail(at, `${b} must be a number ≥ 0${layer ? ' (or null to remove it)' : ''}`);
      else o[b] = t[b];
    }
    if (ABS.some((b) => o[b] != null) && PER_LB.some((b) => o[b] != null)) fail(at, 'use either min/max or min_per_lb/max_per_lb, not both');
    if (o.min != null && o.max != null && o.min > o.max) fail(at, 'min is above max');
    if (o.min_per_lb != null && o.max_per_lb != null && o.min_per_lb > o.max_per_lb) fail(at, 'min_per_lb is above max_per_lb');
    if (t.covered_ca_ox != null) {
      if (k !== 'oxalate_mg') fail(at, 'covered_ca_ox only applies to oxalate_mg');
      else if (!isNum(t.covered_ca_ox) || t.covered_ca_ox <= 0) fail(at, 'covered_ca_ox must be a number > 0');
      else o.covered_ca_ox = t.covered_ca_ox;
    }
    if (t.max_on != null) {
      if (!NUTRIENTS.includes(t.max_on) || t.max_on === k) fail(at, 'max_on must name another nutrient');
      else if (t.max == null) fail(at, 'max_on needs a max');
      else o.max_on = t.max_on;
    }
    if (t.notes != null) {
      if (typeof t.notes !== 'string' || t.notes.length > 2000) fail(at, 'notes must be text (max 2000 chars)');
      else o.notes = t.notes.trim();
    } else if (!layer) o.notes = '';
    out[k] = o;
  }
  return out;
}
const text = (v, at, max, required = false) => {
  if (v == null && !required) return '';
  if (typeof v !== 'string' || !v.trim() || v.length > max) { fail(at, `must be text (max ${max} chars)`); return ''; }
  return v.trim();
};
const keysOnly = (raw, at, allowed) => { for (const k of Object.keys(raw || {})) if (!allowed.includes(k)) fail(at, `unknown key "${k}"`); };

const targets = parseTargets(plan.targets, 'targets', false);

const modules = {};
for (const [name, raw] of Object.entries(plan.modules || {})) {
  const at = `modules.${name}`;
  if (!NAME_RE.test(name)) fail(at, 'module names are lowercase letters, digits and _');
  keysOnly(raw, at, ['label', 'about', 'targets']);
  const notesFile = path.join(SRC, `module-${name}.md`);
  modules[name] = {
    label: text(raw?.label, `${at}.label`, 40, true), about: text(raw?.about, `${at}.about`, 300),
    targets: parseTargets(raw?.targets, `${at}.targets`, true),
    notes: fs.existsSync(notesFile) ? fs.readFileSync(notesFile, 'utf8').trim() : '',
  };
}

const bases = {}, goals = {};
keysOnly(plan.presets, 'presets', ['bases', 'goals']);
for (const [name, raw] of Object.entries(plan.presets?.bases || {})) {
  const at = `presets.bases.${name}`;
  if (!NAME_RE.test(name)) fail(at, 'base names are lowercase letters, digits and _');
  keysOnly(raw, at, ['label', 'targets']);
  bases[name] = { label: text(raw?.label, `${at}.label`, 40, true), targets: parseTargets(raw?.targets, `${at}.targets`, true) };
}
for (const [name, raw] of Object.entries(plan.presets?.goals || {})) {
  const at = `presets.goals.${name}`;
  if (!NAME_RE.test(name)) fail(at, 'goal names are lowercase letters, digits and _');
  keysOnly(raw, at, ['label', 'about', 'modules', 'targets']);
  const mods = raw?.modules ?? [];
  if (!Array.isArray(mods) || mods.some((m) => !modules[m])) fail(`${at}.modules`, `must list modules from: ${Object.keys(modules).join(', ')}`);
  goals[name] = {
    label: text(raw?.label, `${at}.label`, 40, true), about: text(raw?.about, `${at}.about`, 300),
    modules: Array.isArray(mods) ? mods : [], targets: parseTargets(raw?.targets, `${at}.targets`, true),
  };
}

const untracked = plan.untracked ?? [];
if (!Array.isArray(untracked) || untracked.some((k) => !TRACKABLE.includes(k))) fail('untracked', `must list nutrients from: ${TRACKABLE.join(', ')}`);

for (const [name, md] of [['knowledge.md', knowledge], ['reference.md', reference], ...Object.entries(modules).map(([m, v]) => [`module-${m}.md`, v.notes])]) {
  if (md.length > 50000) fail(name, 'too long (max 50,000 chars)');
}
for (const f of fs.readdirSync(SRC)) {
  const m = /^module-(.+)\.md$/.exec(f);
  if (m && !modules[m[1]]) fail(f, `no module "${m[1]}" in plan.yaml`);
}
if (!items.length) fail('plan.yaml', 'no items');

if (errors.length) {
  console.error(`content/nutrition is invalid:\n  - ${errors.join('\n  - ')}`);
  process.exit(1);
}
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify({ version: 2, items, targets, modules, presets: { bases, goals }, untracked, trackable: TRACKABLE, knowledge, reference }, null, 2) + '\n');
console.log(`nutrition: ${items.length} items, ${Object.keys(targets).length} targets, ${Object.keys(modules).length} modules, ${Object.keys(bases).length} bases, ${Object.keys(goals).length} goals -> ${OUT}`);
