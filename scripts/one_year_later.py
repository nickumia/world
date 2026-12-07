#!/usr/bin/env python3
"""Build content/data/one-year-later.json (calendar + map data) from the CSV.

  python3 scripts/one_year_later.py

Input:  content/data/one-year-later.csv   (date, Trip Day, states, overlay places)
Keeps:  each day's "videos" from the existing JSON (edit them there).
Coords: each trip day gets one point, the last place in its overlay text that
        geocodes (OpenStreetMap Nominatim, 1 request/s). Answers are cached in
        content/data/one-year-later.geocache.json, so reruns are offline unless
        a place is new. Days with no usable place keep the previous day's point
        ("approx": true). Side-quest days get a point from SIDE_QUESTS / VIETNAM
        (shown off the route), or none if the location isn't known.
"""
import csv, json, re, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / 'content/data/one-year-later.csv'
OUT = ROOT / 'content/data/one-year-later.json'
CACHE = ROOT / 'content/data/one-year-later.geocache.json'

STATES = {'AL','AK','AZ','AR','CA','CO','CT','DE','FL','GA','ID','IL','IN','IA','KS','KY','LA','ME','MD','MA','MI',
          'MN','MS','MO','MT','NE','NV','NH','NJ','NM','NY','NC','ND','OH','OK','OR','PA','RI','SC','SD','TN','TX',
          'UT','VT','VA','WA','WV','WI','WY','DC'}


# Hand-placed days: geocoder misses or no usable place in the overlay text.
# day: (lat, lng, approx)   approx=True = a guess from the state column only.
OVERRIDES = {
    6: (30.4419, -84.2985, False),    # Florida State (FSU), Tallahassee
    22: (30.4133, -91.1800, False),   # LSU, Baton Rouge
    23: (30.4515, -91.1871, True),
    28: (32.2988, -90.1848, True),    # I-20E into Mississippi -> Jackson
    29: (32.2988, -90.1848, True),
    30: (32.2988, -90.1848, True),
    31: (32.3290, -90.1736, False),   # UMMC, Jackson
    33: (34.7465, -92.2896, True),    # Little Rock
    52: (29.7604, -95.3698, False),   # ISKCON Houston
    54: (29.3272, -98.4806, False),   # San Antonio Missions
    63: (30.3585, -103.6610, False),  # Sul Ross, Alpine TX
    64: (30.3585, -103.6610, True),
    66: (32.8995, -105.9603, True),   # El Paso -> Ruidoso
    73: (36.9034, -104.4391, True),   # Santa Fe -> Trinidad
    74: (37.1695, -104.5005, True),
    88: (41.5466, -109.8682, False),  # Little America, WY
    104: (32.7157, -117.1611, True),  # arrived San Diego
    115: (36.0160, -114.7377, False), # Hoover Dam
    116: (36.1716, -115.1391, False), # Las Vegas (Red Rock, Fremont St)
    117: (36.1716, -115.1391, False),
    123: (39.0202, -120.8180, False), # Yankee Jims Bridge, Foresthill
    126: (40.4977, -121.4207, False), # Lassen Volcanic NP
    135: (58.3019, -134.4197, False), # NYE, Juneau
    166: (43.6275, -89.7710, False),  # Wisconsin Dells
    170: (41.8781, -87.6298, False),  # Chicago area
    187: (39.7817, -89.6501, False),  # Springfield, IL
    193: (36.1659, -86.7844, False),  # Tennessee State Capitol, Nashville
    210: (41.4090, -75.6624, False),  # Scranton
    246: (42.3588, -71.0637, False),  # Massachusetts State House, Boston
    248: (41.8310, -71.4150, False),  # Rhode Island State House, Providence
    250: (41.0340, -73.7629, False),  # Westchester, NY
    252: (40.9170, -72.6620, False),  # eastern Long Island
    282: (35.2271, -80.8431, True),   # no overlays from here on: state column only
    283: (34.0007, -81.0348, True),
    284: (34.0007, -81.0348, True),
    285: (32.0809, -81.0912, True),
    286: (32.0809, -81.0912, True),
    287: (32.0809, -81.0912, True),
    288: (28.5383, -81.3792, True),
    289: (28.5383, -81.3792, True),
    290: (28.5383, -81.3792, True),
}

# Side quests are off the route but still go on the map. One spot per quest,
# except Vietnam (H), which follows each day's caption. Several spots (D) are
# all marked and framed together. A missing letter means the location isn't
# known yet: the map says "location not noted".
LONG_ISLAND = (40.7891, -73.1350, 'Long Island, NY')
SOUTH_FLORIDA = (26.1224, -80.1373, 'South Florida')
SIDE_QUESTS = {  # letter -> one or more spots
    'A': [LONG_ISLAND],
    'B': [(28.5383, -81.3792, 'Orlando, FL')],
    'C': [(40.7608, -111.8910, 'Salt Lake City, UT')],
    'D': [LONG_ISLAND, SOUTH_FLORIDA],
    'E': [(34.7015, -83.7313, 'Helen, GA')],
    'F': [LONG_ISLAND],
    'G': [SOUTH_FLORIDA],
    'I': [LONG_ISLAND],
}
VIETNAM = [  # (caption keyword, name shown, lat, lng)
    ('Phu Quoc', 'Phu Quoc', 10.2270, 103.9638), ('Hanoi', 'Hanoi', 21.0285, 105.8542),
    ('Marble Mountain', 'Marble Mountains', 16.0037, 108.2636), ('Ba Na', 'Ba Na Hills', 15.9977, 107.9880),
    ('Da Nang', 'Da Nang', 16.0544, 108.2022), ('Cu Chi', 'Cu Chi Tunnels', 11.1418, 106.4626),
    ('Saigon', 'Saigon', 10.7769, 106.7009),
]

cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
last_call = 0.0

def geocode(q):
    global last_call
    if q in cache:
        return cache[q]
    wait = 1.1 - (time.time() - last_call)
    if wait > 0:
        time.sleep(wait)
    url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode(
        {'q': q, 'format': 'json', 'limit': 1, 'countrycodes': 'us'})
    req = urllib.request.Request(url, headers={'User-Agent': 'trip-map-geocoder/1.0'})
    try:
        res = json.load(urllib.request.urlopen(req, timeout=20))
    except Exception as e:  # network trouble: don't cache, try again next run
        print('  !', q, e)
        last_call = time.time()
        return None
    last_call = time.time()
    cache[q] = [round(float(res[0]['lat']), 4), round(float(res[0]['lon']), 4)] if res else None
    return cache[q]

def candidates(text, state):
    """Queries for one day, best (end of day) first."""
    out = []
    for seg in reversed([s.strip() for s in text.split('|') if s.strip()]):
        seg = re.sub(r'\([^)]*\)', '', seg).split('·')[0].strip(' .')
        # "A - B, ST" / "A to B, ST": the day ended at the last leg
        legs = re.split(r'\s+-\s+|\s+to\s+', seg)
        end = legs[-1].strip()
        st = re.search(r',\s*([A-Z]{2})$', seg)
        if st and not re.search(r',\s*[A-Z]{2}$', end):
            end = f'{end}, {st.group(1)}'
        for part in (end, seg):
            m = re.search(r'([^,]+),\s*([A-Z]{2})$', part)
            if m and m.group(2) in STATES:
                out += [f'{part}, USA', f'{m.group(1).strip()}, {m.group(2)}, USA']
            elif part and state:
                out.append(f'{part}, {state}, USA')
    seen = set()
    return [q for q in out if not (q in seen or seen.add(q))]

old = {d['date']: d for d in json.loads(OUT.read_text())['days']} if OUT.exists() else {}
old_sq = json.loads(OUT.read_text()).get('sideQuests', {}) if OUT.exists() else {}

days, prev = [], None
for r in csv.DictReader(CSV.open()):
    label = r['Trip Day']
    m = re.match(r'Day (\d+)$', label)
    sq = re.match(r'Side Quest ([A-Z])(?: \(day (\d+) of (\d+)\))?', label)
    states = [s.strip() for s in r['State(s) per kamutiv.com timeline'].split('/') if s.strip() and not s.strip().startswith('Side Quest')]
    places = r['Overlay location / caption text'].strip()
    d = {'date': r['Date'], 'wd': r['Weekday'], 'day': int(m.group(1)) if m else None,
         'sq': sq.group(1) if sq else None, 'sqPart': f'{sq.group(2)}/{sq.group(3)}' if sq and sq.group(2) else None,
         'state': ' / '.join(states), 'places': places, 'videos': old.get(r['Date'], {}).get('videos', [])}
    if sq:
        q = sq.group(1)
        if q == 'H':
            # last place named in the caption ("Saigon - Da Nang" ended in Da Nang)
            hits = [(places.rfind(k), name, la, ln) for k, name, la, ln in VIETNAM if k in places]
            if hits:
                _, name, la, ln = max(hits)
                d.update(lat=la, lng=ln, where=f'{name}, Vietnam')
            elif days and days[-1].get('sq') == 'H' and 'lat' in days[-1]:
                d.update(lat=days[-1]['lat'], lng=days[-1]['lng'], where=days[-1]['where'])
        elif q in SIDE_QUESTS:
            spots = SIDE_QUESTS[q]
            d.update(lat=spots[0][0], lng=spots[0][1], where=' + '.join(sp[2] for sp in spots))
            if len(spots) > 1:
                d['spots'] = [[la, ln] for la, ln, _ in spots]
    if m:
        pt = None
        if d['day'] in OVERRIDES:
            la, ln, ap = OVERRIDES[d['day']]
            d.update(lat=la, lng=ln, approx=ap)
            prev = {**d}
            days.append(d)
            continue
        for q in candidates(places, states[-1] if states else ''):
            pt = geocode(q)
            if pt:
                break
        approx = pt is None
        if pt is None and states and (prev is None or (prev.get('state') or '').split(' / ')[-1] != states[-1]):
            pt = geocode(f'{states[-1]}, USA')  # new state, nothing named: state centre
        pt = pt or (prev and [prev['lat'], prev['lng']])
        if pt:
            d.update(lat=pt[0], lng=pt[1], approx=approx)
        prev = {**d}
        print(f"{d['date']} Day {d['day']:>3} {'~' if approx else ' '} {pt}  {places[:60]}")
    days.append(d)

CACHE.write_text(json.dumps(cache, indent=0, sort_keys=True, ensure_ascii=False) + '\n')
OUT.write_text(json.dumps({'days': days, 'sideQuests': old_sq}, ensure_ascii=False, indent=0) + '\n')
print('wrote', OUT.relative_to(ROOT), len(days), 'days;', sum(1 for d in days if d.get('approx')), 'approximate')
