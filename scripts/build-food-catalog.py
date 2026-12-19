#!/usr/bin/env python3
"""Build the /nutrition food catalog (#191) from USDA FoodData Central.

    python3 -I scripts/build-food-catalog.py <unzipped SR Legacy CSV folder>

Download "SR Legacy" (CSV, April 2018) from
https://fdc.nal.usda.gov/download-datasets and unzip it into an empty folder
first. The data is public domain, and SR Legacy is frozen, so this only needs
to run again when the rules below change. The output is committed:

    public/data/usda-foods-v2.json

The page downloads it the first time someone searches beyond their own foods
and searches it in the browser: no database or extra lambda calls. The lambda
never reads it. When a catalog food is favorited or logged, the page sends
that food's record and it becomes the person's own copy, which they can edit.

Each food gets one everyday serving unit (cup, slice, medium, ...; bulk sizes
like lb, package or can are skipped; oz is the fallback) with nutrients per
1 of that unit. Oxalate isn't in USDA data: catalog foods carry no oxalate,
and the page marks it as unknown rather than 0. The same goes for any nutrient
a food has no number for (null in the file): SR Legacy lists trans fat for
only some foods, so the page shows those as unknown too.

Fats: fat_g is total fat; unsaturated_fat_g is mono + poly (only when both
are listed); saturated_fat_g and trans_fat_g are as listed.

Rename the output (v2, ...) when its format changes, so cached copies of the
old file are never read as the new one.
"""
import csv
import json
import os
import re
import sys

# v2 adds fat_g, saturated_fat_g, unsaturated_fat_g, trans_fat_g.
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'public', 'data', 'usda-foods-v2.json')

# Our nutrient key -> FDC nutrient ids, first one present wins.
NUTRIENTS = {
    'protein_g': ['1003'], 'calcium_mg': ['1087'], 'sodium_mg': ['1093'], 'potassium_mg': ['1092'],
    'vitamin_c_mg': ['1162'], 'b12_mcg': ['1178'], 'sugar_g': ['2000', '1063'], 'magnesium_mg': ['1090'],
    'fiber_g': ['1079'], 'fat_g': ['1004'], 'saturated_fat_g': ['1258'], 'trans_fat_g': ['1257'],
    'calories_kcal': ['1008', '2048', '2047'],
}
EPA, DHA, WATER = '1278', '1272', '1051'   # omega-3 here is EPA + DHA (g -> mg); water -> fluid_oz for drinks
MONO, POLY = '1292', '1293'                 # unsaturated fat = mono + poly
KEYS = list(NUTRIENTS) + ['unsaturated_fat_g', 'omega3_mg', 'fluid_oz']
ML_PER_OZ, G_PER_OZ = 29.5735, 28.3495

# FDC food category -> the section a food is listed under once it's yours.
SECTIONS = {
    'Dairy and Egg Products': 'Dairy', 'Fruits and Fruit Juices': 'Fruits', 'Vegetables and Vegetable Products': 'Vegetables',
    'Beverages': 'Drinks', 'Alcoholic Beverages': 'Drinks', 'Legumes and Legume Products': 'Protein',
    'Poultry Products': 'Protein', 'Pork Products': 'Protein', 'Beef Products': 'Protein', 'Finfish and Shellfish Products': 'Protein',
    'Lamb, Veal, and Game Products': 'Protein', 'Sausages and Luncheon Meats': 'Protein',
    'Breakfast Cereals': 'Carbs', 'Baked Products': 'Carbs', 'Cereal Grains and Pasta': 'Carbs',
    'Snacks': 'Snacks', 'Sweets': 'Snacks', 'Nut and Seed Products': 'Snacks',
}
SKIP_CATEGORIES = {'Baby Foods', 'Quality Control Materials'}
# Portions too big (or too odd) to be one tap.
BULK = re.compile(r'\b(lb|lbs|package|pkg|jar|can|container|bottle|loaf|pie|cake|pizza|roast|yields?|recipe|batch|head|bunch|stalk)\b', re.I)
MAX_UNIT, MAX_NAME, MAX_SERVING = 30, 80, 80


def rows(folder, name):
    with open(os.path.join(folder, name + '.csv'), newline='', encoding='utf-8') as f:
        yield from csv.DictReader(f)


def sig(v):
    """3 significant digits keeps the file small without changing anything that shows."""
    if not v:
        return 0
    return float(f'{v:.3g}')


def unit_text(modifier):
    m = re.sub(r'\s+', ' ', modifier).strip()
    if len(m) > MAX_UNIT:
        m = re.sub(r'\s*\(.*?\)', '', m).strip()   # 'medium (2-3/4" dia)' -> 'medium'
    if len(m) > MAX_UNIT:
        m = m.split(',')[0].strip()
    return m if 0 < len(m) <= MAX_UNIT else None


# Unit preference: medium, then another whole thing (slice, piece), then a
# measure (cup, tbsp; 'cup slices' is a measure), then a weight (oz).
WHOLE = re.compile(r'\b(slice|piece|medium|large|small|item|bar|cookie|fillet|link|patty|muffin|bagel|tortilla|waffle|pancake|fruit|each|roll|biscuit|sandwich|wedge|stick|cube|egg|serving|scoop|cracker|chip|nugget|strip|leaf|spear|floret|clove|stalk|cupcake|donut|doughnut)s?\b', re.I)
MEASURE = re.compile(r'\b(cup|tbsp|tablespoon|tsp|teaspoon|fl oz|cubic inch|shot|glass)s?\b', re.I)


def pick_portion(portions):
    """(unit, default_servings, grams per 1 unit, serving text) for a food."""
    best = None
    for p in sorted(portions, key=lambda p: int(p['seq_num'] or 0)):
        try:
            amount, grams = float(p['amount'] or 1), float(p['gram_weight'])
        except ValueError:
            continue
        mod = re.sub(r'\s+', ' ', p['modifier'] or p['portion_description']).strip()
        if not (0 < amount <= 4) or grams <= 0 or BULK.search(mod):
            continue
        unit = unit_text(mod)
        if not unit:
            continue
        tier = 0 if re.match(r'medium\b', mod) else 2 if MEASURE.search(mod) else 1 if WHOLE.search(mod) else 3
        if best is None or tier < best[0]:
            best = (tier, unit, amount, grams / amount, f'{amount:g} {mod} = {grams:g} g'[:MAX_SERVING])
    if best:
        return best[1:]
    return 'oz', 1, G_PER_OZ, f'1 oz = {G_PER_OZ:g} g'


def main(folder):
    categories = {r['id']: r['description'] for r in rows(folder, 'food_category')}
    foods = {r['fdc_id']: r for r in rows(folder, 'food')}
    per100 = {}
    for r in rows(folder, 'food_nutrient'):
        if r['fdc_id'] in foods and r['amount'] != '':
            per100.setdefault(r['fdc_id'], {})[r['nutrient_id']] = float(r['amount'])
    portions = {}
    for r in rows(folder, 'food_portion'):
        portions.setdefault(r['fdc_id'], []).append(r)

    out = []
    for fdc, f in foods.items():
        category = categories.get(f['food_category_id'], '')
        if category in SKIP_CATEGORIES:
            continue
        name = re.sub(r'\s*\(Includes foods for USDA.s Food Distribution Program\)', '', f['description'])
        name = re.sub(r'\s+', ' ', name).strip()
        if not name:
            continue
        if len(name) > MAX_NAME:
            name = name[:MAX_NAME - 1].rstrip(' ,') + '…'
        n = per100.get(fdc, {})
        unit, default, grams, serving = pick_portion(portions.get(fdc, []))
        scale = grams / 100
        vals = {}
        for key, ids in NUTRIENTS.items():
            v = next((n[i] for i in ids if i in n), None)
            if v is not None:
                vals[key] = v * scale
        if MONO in n and POLY in n:
            vals['unsaturated_fat_g'] = (n[MONO] + n[POLY]) * scale
        if EPA in n or DHA in n:
            vals['omega3_mg'] = (n.get(EPA, 0) + n.get(DHA, 0)) * 1000 * scale
        section = SECTIONS.get(category, 'Other')
        if (section == 'Drinks' or name.startswith('Milk,') or 'juice' in name.lower()) and WATER in n:
            vals['fluid_oz'] = n[WATER] * scale / ML_PER_OZ   # 1 g of water ≈ 1 ml
        out.append([int(fdc), name, section, unit, sig(default), serving, *[sig(vals[k]) if k in vals else None for k in KEYS]])

    out.sort(key=lambda r: r[1].lower())
    doc = {'v': 2, 'source': 'USDA FoodData Central, SR Legacy (April 2018), public domain',
           'keys': KEYS, 'fields': ['fdc_id', 'name', 'section', 'unit', 'default_servings', 'serving', *KEYS], 'foods': out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(',', ':'))
        fh.write('\n')
    print(f'{len(out)} foods -> {os.path.relpath(OUT)} ({os.path.getsize(OUT) / 1e6:.2f} MB)')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
