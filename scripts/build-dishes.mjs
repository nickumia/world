#!/usr/bin/env node
// Works out content/nutrition/dishes.json: the nutrients in one unit of each
// food and home-cooked dish in content/nutrition/dishes.yaml, from USDA ingredients.
//
//   node scripts/build-dishes.mjs <SR Legacy .json> <survey (FNDDS) .json>
//
// Run it after changing a recipe and commit both files. The two inputs are the
// JSON downloads "SR Legacy" (April 2018) and "FNDDS" (October 2024) at
// https://fdc.nal.usda.gov/download-datasets, unzipped. Both are public domain.
//
// Where USDA has no number for an ingredient, the most it could add is worked
// out: sugar and fiber can't pass its carbs, a kind of fat can't pass its total
// fat, and other nutrients have no limit. If all the gaps together could add
// over 1 g to a unit, the dish lists that nutrient as unknown, never as 0.
// Oxalate, which USDA doesn't have, always is.
import fs from 'node:fs';
import YAML from 'yaml';

const SRC = 'content/nutrition/dishes.yaml', OUT = 'content/nutrition/dishes.json';
// our key: [USDA nutrient ids (first one present), multiply by]
const NUTRIENTS = {
  protein_g: [[1003]], calcium_mg: [[1087]], sodium_mg: [[1093]], potassium_mg: [[1092]], vitamin_c_mg: [[1162]],
  b12_mcg: [[1178]], sugar_g: [[2000, 1063]], magnesium_mg: [[1090]], fiber_g: [[1079]], calories_kcal: [[1008, 2048, 2047]],
  fat_g: [[1004]], saturated_fat_g: [[1258]], trans_fat_g: [[1257]],
};
// The USDA nutrient (carbs, total fat) that each of these is a part of.
const CEILING = { sugar_g: 1005, fiber_g: 1005, saturated_fat_g: 1004, unsaturated_fat_g: 1004, trans_fat_g: 1004 };
// How much of these ingredients' sugar is added sugar. Condensed milk: the
// rest is the milk's own. Rice cake: made with sugar; coconut milk has little.
// Ketchup, relish, gelatin dessert, ice cream, graham crust: about these shares.
const ADDED = { 169655: 1, 168833: 1, 171275: 0.8, 2708345: 1, 168556: 0.8, 168561: 0.9, 169596: 1, 167575: 0.75, 167520: 1,
  // everyday foods: sweets and drinks, then breads, spreads and sauces
  174852: 1, 173210: 1, 169640: 1, 169661: 1, 169641: 1, 172758: 0.95, 172716: 1, 167587: 0.85, 170273: 1, 175011: 0.6, 167542: 0.95, 171646: 0.6, 171285: 0.6,
  174924: 1, 172688: 1, 172675: 1, 172796: 1, 175049: 1, 175063: 1, 174987: 0.8, 175038: 0.7, 173884: 1, 174266: 0.6, 174523: 0.9, 173592: 0.6, 171009: 1, 171192: 0.2, 172446: 0.9 };

// Where one entry skips a number, take it from USDA's other entry for the same
// food: coconut milk (canned: raw), shrimp, sticky rice (white rice).
const FILL_FROM = { 170173: 170172, 175179: 174210, 168883: 168877 };

const files = process.argv.slice(2);
if (files.length !== 2) { console.error('Usage: node scripts/build-dishes.mjs <SR Legacy .json> <FNDDS .json>'); process.exit(1); }
const usda = new Map();
for (const f of files) {
  const doc = JSON.parse(fs.readFileSync(f, 'utf8'));
  for (const food of Object.values(doc)[0]) {
    usda.set(food.fdcId, { name: food.description, n: new Map(food.foodNutrients.map((x) => [x.nutrient.id, x.amount])) });
  }
}
for (const [id, other] of Object.entries(FILL_FROM)) {
  const n = usda.get(+id).n;
  for (const [k, v] of usda.get(other).n) if (n.get(k) == null) n.set(k, v);
}
const per100 = (food, ids) => ids.map((i) => food.n.get(i)).find((v) => v != null);
const unsaturated = (food) => {
  const a = food.n.get(1292), b = food.n.get(1293);
  return a != null && b != null ? a + b : undefined;
};
const round = (v) => (v >= 100 ? Math.round(v) : v >= 10 ? Math.round(v * 10) / 10 : Math.round(v * 100) / 100);

const out = {};
for (const dishes of Object.values(YAML.parse(fs.readFileSync(SRC, 'utf8')))) {
  for (const d of dishes) {
    const parts = Object.entries(d.ingredients).map(([label, [id, grams]]) => {
      const food = usda.get(id);
      if (!food) throw new Error(`${d.id}: no USDA food ${id} (${label})`);
      return { id, grams, food };
    });
    const nutrients = {}, unknown = ['oxalate_mg'];
    const total = (key, value) => {
      const gap = parts.filter((p) => value(p.food) == null)
        .reduce((t, p) => t + (p.food.n.get(CEILING[key]) ?? Infinity) * p.grams / 100, 0) / d.makes;
      if (gap > 1) { unknown.push(key); return; }
      nutrients[key] = round(parts.reduce((t, p) => t + (value(p.food) ?? 0) * p.grams / 100, 0) / d.makes);
    };
    for (const [key, [ids]] of Object.entries(NUTRIENTS)) total(key, (f) => per100(f, ids));
    total('unsaturated_fat_g', unsaturated);
    const added = parts.reduce((t, p) => t + (ADDED[p.id] ?? 0) * (per100(p.food, [2000, 1063]) ?? 0) * p.grams / 100, 0) / d.makes;
    if (added && nutrients.sugar_g != null) nutrients.added_sugar_g = Math.min(nutrients.sugar_g, round(added));
    if (d.fluid_oz) nutrients.fluid_oz = d.fluid_oz;
    out[d.id] = { recipe: JSON.stringify([d.makes, d.fluid_oz ?? 0, d.ingredients]), nutrients, unknown };
  }
}
// One food per line, so a changed recipe is a one-line diff.
fs.writeFileSync(OUT, `{\n${Object.entries(out).map(([id, d]) => `${JSON.stringify(id)}: ${JSON.stringify(d)}`).join(',\n')}\n}\n`);
console.log(`${Object.keys(out).length} dishes -> ${OUT}`);
