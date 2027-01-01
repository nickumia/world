#!/usr/bin/env python3
"""Sorts a music folder into groups, using the report from music_check.py.

Step 1, plan (changes nothing):
    python3 organize_music.py /srv/music
  Writes ~/music-report/plan.csv and plan_summary.txt: every move it would make,
  with the group it picked and why.

Step 2, apply the plan (moves files, deletes nothing):
    python3 organize_music.py /srv/music --apply
  Moves songs as plan.csv says (you can edit plan.csv first), repoints old
  playlists to the new places, and writes undo.csv.

Undo everything step 2 did:
    python3 organize_music.py /srv/music --undo

Groups: English, International, Hindi, Soundtracks (instrumental, game, movie, TV),
Mixes, Fusions, Bhajans, Soca-Chutney.
Extra copies go to _extras/, damaged songs to _damaged/, unsure ones to _review/,
old playlist files to _old_playlists/. Fixed playlists are written at the top of
the music folder as .m3u8 with relative paths, so they work in VLC anywhere.

Copyright (c) 2026 nickumia. MIT license:
https://github.com/nickumia/world/blob/main/LICENSE
Guide: https://setsunaya.com/commons/guides/music
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".wma", ".alac", ".aiff", ".aif"}
PLAYLIST_EXT = {".m3u", ".m3u8", ".xspf", ".pls"}
SPECIAL = {"_extras", "_damaged", "_review", "_old_playlists"}
GROUPS = ["English", "Movie-Show Songs", "International", "Hindi", "Soundtracks", "Mixes", "Fusions", "Bhajans", "Soca-Chutney"]
MIX_MIN_S = 600  # 10 minutes: shorter blends are Fusions, longer are Mixes

BHAJAN = re.compile(r"\b(bhajan|bhajans|aart[hi]|arti|chalisa|mantra|stotr|stotram|stuti|kirtan|keertan|devotional|bhakti|"
                    r"namavali|ashtakam|ashtak|shloka?|sloka|hanuman|ganesh|ganpati|ganapati|krishna|govind|shiva|shiv|"
                    r"mahadev|durga|lakshmi|laxmi|saraswati|om namah|gayatri|sai baba|vishnu|jai mata|mata di|"
                    r"sankat|sundar ?kand|ramayan|bhajana)\b")
SOCA = re.compile(r"\b(soca|chutney|calypso|parang|road march)\b")
SOCA_ARTISTS = {"machel montano", "bunji garlin", "kes", "kes the band", "destra", "destra garcia", "fay-ann lyons",
                "rikki jai", "ravi b", "adesh samaroo", "drupatee", "drupatee ramgoonai", "sundar popo", "kmc",
                "nadia batson", "patrice roberts", "iwer george", "olatunji", "skinny fabulous", "lil rick", "alison hinds",
                "rupee", "edwin yearwood", "farmer nappy", "voice", "nailah blackman", "erphaan alves", "kerwin du bois",
                "neil iwer george", "ricky t", "terry gajraj", "babla", "kanchan", "babla kanchan", "dil-e-nadan",
                "raymond ramnarine", "ki", "ki and the band", "omardath maharaj", "nisha b", "chris garcia"}
SOUNDTRACK_STRONG = re.compile(
    r"\b(pokemon|pok[eé]mon|naruto|boruto|dragon ?ball|one piece|bleach|digimon|yu-?gi-?oh|sailor moon|"
    r"attack on titan|shingeki|demon slayer|kimetsu|my hero academia|death note|fullmetal|cowboy bebop|"
    r"evangelion|gundam|studio ghibli|ghibli|totoro|spirited away|zelda|super mario|smash bros|kirby|metroid|"
    r"final fantasy|kingdom hearts|chrono trigger|sonic the hedgehog|minecraft|undertale|tetris|street fighter|"
    r"mortal kombat|super smash|animal crossing|skyrim|elder scrolls|witcher|star wars|"
    r"harry potter|lord of the rings|game of thrones|jurassic park|"
    r"pirates of the caribbean|anime|bgm|8 ?bit|chiptune|instrumental|theme song|opening theme|"
    r"ending theme|title theme|main theme|video game|game music)\b")
SOUNDTRACK_ARTISTS = {"hans zimmer", "john williams", "joe hisaishi", "koji kondo", "nobuo uematsu", "yoko kanno",
                      "howard shore", "ramin djawadi", "ennio morricone", "danny elfman", "james horner",
                      "alan silvestri", "michael giacchino", "ludwig goransson", "toby fox", "c418",
                      "junichi masuda", "go ichinose", "shiro sagisu", "yasuharu takanashi", "toshio masuda",
                      "yoko shimomura", "jeremy soule", "martin o'donnell", "two steps from heaven",
                      "audiomachine", "thomas bergersen", "the piano guys", "lindsey stirling"}
SOUNDTRACK_WEAK = re.compile(r"soundtrack|\bost\b|\bscore\b|anime|video ?game|\bgame\b|instrumental|"
                             r"stage ?& ?screen|film|cinematic|classical")
MIX_WORDS = re.compile(r"\b(mashup|mash up|mash-up|medley|megamix|mega mix|mixtape|dj mix|non ?stop|nonstop|jukebox|"
                       r"mix set|live set|minimix|mini mix|bollywood mix|party mix)\b")
FUSION_WORDS = re.compile(r"\b(fusion|mashup|mash up|mash-up|medley)\b")
PAIR_WORDS = re.compile(r"\s(x|vs\.?|versus)\s")
HINDI_WORDS = re.compile(r"\b(dil|pyaar|pyar|ishq|mohabbat|tere|tera|teri|mera|meri|mere|tum|tumhe|tujhe|mujhe|sajna|"
                         r"saiyaan|saiyan|jaana|zindagi|kabhi|hain|nahi|nahin|kya|yaara|sanam|raat|kuch|piya|mahi|"
                         r"mahiya|soniye|sohni|jiya|naina|nainon|aankhen|ankhiyan|chand|chaand|dilwale|aashiqui|"
                         r"humko|hum|tujhse|bahut|saathiya|deewana|diwana|deewani|kahin|kahan|jaane|hoga|hogi|"
                         r"lagi|lagaa|balam|sajan|sapna|sapne|baarish|tera|teri|pehla|pehli|ghar|duniya|khuda|"
                         r"rabba|rab|maahi|mitwa|kudi|munda|gallan|nachle|nach|dhoom|jalwa)\b")
HINDI_ARTISTS = {"arijit singh", "lata mangeshkar", "kishore kumar", "mohammed rafi", "mohd rafi", "asha bhosle",
                 "shreya ghoshal", "sonu nigam", "udit narayan", "alka yagnik", "kumar sanu", "shaan", "atif aslam",
                 "a r rahman", "ar rahman", "a.r. rahman", "pritam", "vishal shekhar", "vishal dadlani",
                 "shankar mahadevan", "shankar ehsaan loy", "sunidhi chauhan", "kk", "neha kakkar", "badshah",
                 "yo yo honey singh", "honey singh", "mika singh", "jubin nautiyal", "armaan malik", "mohit chauhan",
                 "rahat fateh ali khan", "nusrat fateh ali khan", "sukhwinder singh", "kailash kher", "javed ali",
                 "shilpa rao", "palak muchhal", "darshan raval", "b praak", "guru randhawa", "diljit dosanjh",
                 "anu malik", "nadeem shravan", "jatin lalit", "himesh reshammiya", "salim sulaiman", "amit trivedi",
                 "lucky ali", "kavita krishnamurthy", "sadhana sargam", "abhijeet", "sapna mukherjee", "hariharan",
                 "jagjit singh", "pankaj udhas", "tulsi kumar", "dhvani bhanushali", "sachet tandon", "asees kaur",
                 "neeti mohan", "benny dayal", "vishal mishra", "tanishk bagchi", "sachin jigar", "ankit tiwari"}
HINDI_GENRES = re.compile(r"bollywood|hindi|filmi|indian|desi|bhangra|punjabi|qawwali|ghazal")
INTL_GENRES = re.compile(r"latin|reggaeton|salsa|bachata|merengue|cumbia|k-?pop|j-?pop|c-?pop|kpop|jpop|french|"
                         r"spanish|arabic|turkish|afro|kizomba|samba|bossa|fado|tamil|telugu|kollywood|tollywood")
FOLDER_HINTS = [  # folder names in the old path
    (re.compile(r"soundtrack|\bost\b|anime|\bgames?\b|instrumental|pokemon|naruto|\btv\b|movie"), "Soundtracks"),
    (re.compile(r"bhajan|devotional|aarti|bhakti"), "Bhajans"),
    (re.compile(r"soca|chutney|calypso|carnival"), "Soca-Chutney"),
    (re.compile(r"mashup|mash up|fusion"), "Fusions"),
    (re.compile(r"\bmix(es)?\b|\bdj\b|mixtape"), "Mixes"),
    (re.compile(r"bollywood|hindi|filmi|desi|bhangra|punjabi"), "Hindi"),
    (re.compile(r"international|latin|spanish|french|k-?pop|tamil|telugu|arabic"), "International"),
    (re.compile(r"english"), "English"),
]
JUNK_NAME = re.compile(r"^(track ?\d*|audio ?\d*|aud[-_ ]?\d+.*|rec[-_ ]?\d+.*|voice ?\d*|unknown|untitled|\d+)$")


def low(s):
    return unicodedata.normalize("NFKC", s or "").lower()


def has_script(text, names):
    for ch in text:
        if ch.isalpha() and ord(ch) > 0x2FF:
            try:
                n = unicodedata.name(ch)
            except ValueError:
                continue
            if any(n.startswith(x) for x in names):
                return True
    return False


def non_latin(text):
    for ch in text:
        if ch.isalpha() and ord(ch) > 0x2FF:
            try:
                n = unicodedata.name(ch)
            except ValueError:
                return True
            if not n.startswith(("LATIN", "DEVANAGARI", "MODIFIER")):
                return True
    return False


def clean_part(s, fallback):
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", s or "").strip(" .")
    s = re.sub(r"\s+", " ", s)
    return (s[:80].strip(" .") or fallback)


def clean_filename(name):
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"\s*\(\d+\)\s*$|\s*-\s*copy(\s*\(\d+\))?\s*$", "", stem, flags=re.I).strip() or stem
    return clean_part(stem, "song") + ext.lower()


def get_genre(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=genre", "-of", "json", path],
                       capture_output=True, text=True, errors="replace")
    try:
        tags = json.loads(r.stdout or "{}").get("format", {}).get("tags", {})
    except json.JSONDecodeError:
        return ""
    return next((v for k, v in tags.items() if k.lower() == "genre"), "")


def classify(row, genre):
    """Returns (group, confidence, reason)."""
    rel = row["path"]
    artist, title, album = row["artist"], row["title"], row["album"]
    folders = low(os.path.dirname(rel))
    stem = os.path.splitext(os.path.basename(rel))[0]
    words = low(" ".join([artist, title, album, stem]))
    words_n = re.sub(r"[_\-.]+", " ", words)
    g = low(genre)
    dur = float(row.get("decoded_s") or 0)
    a = low(artist).strip()

    # song-name words only (an artist like Udit Narayan shouldn't make a song a bhajan)
    name_n = re.sub(r"[_\-.]+", " ", low(" ".join([title, album, stem])))
    # explicit groups first
    if BHAJAN.search(name_n) or "devotional" in g or "bhajan" in g:
        return "Bhajans", "high" if ("bhajan" in name_n or "devotional" in g) else "medium", "devotional words"
    if SOCA.search(name_n) or SOCA.search(g) or a in SOCA_ARTISTS:
        return "Soca-Chutney", "high", "soca/chutney name, genre or artist"
    if MIX_WORDS.search(name_n) or FUSION_WORDS.search(name_n):
        if dur >= MIX_MIN_S:
            return "Mixes", "high", f"mix words, {round(dur / 60)} min"
        return "Fusions", "high" if FUSION_WORDS.search(name_n) else "medium", f"blend words, {round(dur / 60)} min"
    if SOUNDTRACK_STRONG.search(name_n) or a in SOUNDTRACK_ARTISTS:
        return "Soundtracks", "high", "show, game, composer or instrumental words"
    for rx, grp in FOLDER_HINTS:
        if rx.search(folders):
            if grp in ("Mixes", "Fusions"):
                grp = "Mixes" if dur >= MIX_MIN_S else "Fusions"
            return grp, "medium", f"old folder name: {os.path.dirname(rel)}"
    if dur >= 900:
        return "Mixes", "medium", f"{round(dur / 60)} min long"
    if PAIR_WORDS.search(low(title or stem)) and dur < MIX_MIN_S and not a:
        return "Fusions", "low", "two names joined by x or vs (could be a collab)"
    if has_script(words, ("DEVANAGARI",)) or HINDI_GENRES.search(g) or a in HINDI_ARTISTS:
        return "Hindi", "high", "Hindi script, genre or artist"
    if SOUNDTRACK_WEAK.search(g) or re.search(r"soundtrack|\bost\b|original score", low(album)):
        return "Soundtracks", "medium", "soundtrack genre or album"
    if non_latin(words) or INTL_GENRES.search(g):
        return "International", "high", "non-English script or genre"
    hindi_hits = len(set(HINDI_WORDS.findall(words_n)))
    if hindi_hits >= 2:
        return "Hindi", "medium", "Hindi words in the name"
    if hindi_hits == 1:
        return "Hindi", "low", "one Hindi-looking word"
    if not artist and not title and JUNK_NAME.match(low(stem).strip()):
        return "_review", "low", "no tags and no useful name"
    if re.search(r"[áéíóúñãõçàèìòùâêîôûäëïöü¿¡]", low(title or stem)):
        return "International", "low", "accented letters in the title"
    return "English", "high" if (artist and title) else "medium", "no other signal"


def target_for(group, row, filename):
    artist = clean_part(row["artist"], "_Unknown artist")
    album = clean_part(row["album"], "")
    if group in ("English", "International", "Soca-Chutney"):
        return os.path.join(group, artist, filename)
    if group in ("Hindi", "Soundtracks"):
        return os.path.join(group, album or artist, filename)
    if group == "_review":
        return os.path.join("_review", filename)
    return os.path.join(group, filename)


def make_plan(root, report_dir, jobs):
    files_csv = os.path.join(report_dir, "files.csv")
    if not os.path.exists(files_csv):
        sys.exit(f"No {files_csv}. Run music_check.py first.")
    with open(files_csv, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if os.path.exists(os.path.join(root, r["path"]))]
    if not rows:
        sys.exit("None of the songs in files.csv are in this folder anymore.")
    keepers = [r for r in rows if r["pick"] in ("keep", "broken")]
    print(f"{len(rows)} songs in the report, {len(keepers)} distinct. Reading genre tags...", flush=True)
    with ThreadPoolExecutor(jobs) as pool:
        genres = list(pool.map(lambda r: get_genre(os.path.join(root, r["path"])), keepers))

    plan, used = [], set()

    def unique(rel):
        base, ext = os.path.splitext(rel)
        cand, n = rel, 2
        while cand.lower() in used or (os.path.exists(os.path.join(root, cand)) and cand != rel_src[0]):
            cand = f"{base} ({n}){ext}"
            n += 1
        used.add(cand.lower())
        return cand

    rel_src = [None]
    keeper_group = {}
    for r, genre in zip(keepers, genres):
        grp, conf, why = classify(r, genre)
        name = clean_filename(os.path.basename(r["path"]))
        if r["pick"] == "broken":
            dest = os.path.join("_damaged", grp, name)
            why = f"damaged ({r['flags']}); would be {grp}"
        else:
            dest = target_for(grp, r, name)
        rel_src[0] = r["path"]
        dest = unique(dest)
        keeper_group[r["group"]] = dest
        plan.append({"action": "move", "group": grp if r["pick"] == "keep" else "_damaged", "confidence": conf,
                     "reason": why, "genre": genre, "from": r["path"], "to": dest, "same_song_as": ""})
    for r in rows:
        if r["pick"] != "extra":
            continue
        rel_src[0] = r["path"]
        dest = unique(os.path.join("_extras", r["path"]))
        plan.append({"action": "move", "group": "_extras", "confidence": "", "reason": f"extra copy ({r['flags'] or 'fine'})",
                     "genre": "", "from": r["path"], "to": dest, "same_song_as": keeper_group.get(r["group"], "")})
    for p in plan:
        if p["from"] == p["to"]:
            p["action"] = "stay"

    cols = ["action", "group", "confidence", "reason", "genre", "from", "to", "same_song_as"]
    with open(os.path.join(report_dir, "plan.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(plan)

    gc = Counter(p["group"] for p in plan)
    conf = Counter((p["group"], p["confidence"]) for p in plan if p["group"] in GROUPS)
    lines = [f"Plan for {root} (nothing moved yet)", ""]
    for gname in GROUPS + ["_review", "_damaged", "_extras"]:
        extra = ""
        if gname in GROUPS:
            extra = "  (" + ", ".join(f"{c} {conf[(gname, c)]}" for c in ("high", "medium", "low") if conf[(gname, c)]) + ")"
        lines.append(f"{gname:14} {gc[gname]:6}{extra}")
    lines += ["", "Low-confidence picks (worth a look):"]
    lines += [f"  {p['group']:13} {p['from']}  [{p['reason']}]" for p in plan if p["confidence"] == "low"][:300]
    with open(os.path.join(report_dir, "plan_summary.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines[:13]))
    print(f"\nPlan written to {report_dir}/plan.csv and plan_summary.txt. Nothing was moved.")


# ---------- playlists ----------

def read_playlist(path):
    """Returns list of (entry_text, extinf_or_title)."""
    ext = os.path.splitext(path)[1].lower()
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    items = []
    if ext == ".xspf":
        try:
            tree = ET.fromstring(text)
        except ET.ParseError:
            return items
        for tr in tree.iter():
            if tr.tag.endswith("track"):
                loc = next((c.text for c in tr if c.tag.endswith("location") and c.text), None)
                title = next((c.text for c in tr if c.tag.endswith("title") and c.text), "")
                if loc:
                    items.append((loc.strip(), title))
    elif ext == ".pls":
        for line in text.splitlines():
            m = re.match(r"\s*File\d+\s*=\s*(.+)", line, re.I)
            if m:
                items.append((m.group(1).strip(), ""))
    else:
        info = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("#EXTINF"):
                info = line
            elif line and not line.startswith("#"):
                items.append((line, info))
                info = ""
    return items


def entry_to_path(entry, pl_dir):
    e = entry
    if e.lower().startswith("file://"):
        e = urllib.parse.unquote(urllib.parse.urlparse(e).path)
        if re.match(r"^/[A-Za-z]:/", e):
            e = e[1:]
    elif re.match(r"^[a-z]+://", e, re.I):
        return None  # web stream, keep as is
    else:
        e = urllib.parse.unquote(e) if "%" in e else e
    e = e.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", e) or e.startswith("/"):
        return e
    return os.path.normpath(os.path.join(pl_dir, e))


def fix_playlists(root, mapping_abs, report_dir, log):
    """mapping_abs: old absolute path -> new absolute path. Writes fixed .m3u8 at root."""
    by_name = defaultdict(set)
    for old, new in mapping_abs.items():
        by_name[os.path.basename(old).lower()].add(new)
    for dirpath, dirnames, filenames in os.walk(root):
        for d in list(dirnames):
            if d in SPECIAL or d.startswith("."):
                dirnames.remove(d)
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() not in PLAYLIST_EXT:
                continue
            ppath = os.path.join(dirpath, fn)
            items = read_playlist(ppath)
            out_lines, found, missing = ["#EXTM3U"], 0, []
            for entry, info in items:
                p = entry_to_path(entry, dirpath)
                if p is None:
                    out_lines += ([info] if info.startswith("#EXTINF") else []) + [entry]
                    found += 1
                    continue
                new = mapping_abs.get(os.path.normpath(p))
                if not new and os.path.exists(p) and (p == root or p.startswith(root + os.sep)):
                    new = p
                if not new:
                    cands = by_name.get(os.path.basename(p).lower(), set())
                    if len(cands) == 1:
                        new = next(iter(cands))
                if new:
                    found += 1
                    if info.startswith("#EXTINF"):
                        out_lines.append(info)
                    out_lines.append(os.path.relpath(new, root).replace(os.sep, "/"))
                else:
                    missing.append(entry)
            name = clean_part(os.path.splitext(fn)[0], "playlist") + ".m3u8"
            dest = os.path.join(root, name)
            n = 2
            while os.path.exists(dest):
                dest = os.path.join(root, f"{os.path.splitext(name)[0]} ({n}).m3u8")
                n += 1
            old_dest = os.path.join(root, "_old_playlists", os.path.relpath(ppath, root))
            os.makedirs(os.path.dirname(old_dest), exist_ok=True)
            os.rename(ppath, old_dest)
            log.writerow([old_dest, ppath])
            with open(dest, "w", encoding="utf-8") as fh:
                fh.write("\n".join(out_lines) + "\n")
            log.writerow(["CREATED", dest])
            print(f"  playlist {fn}: {found} found, {len(missing)} missing -> {os.path.basename(dest)}")
            if missing:
                with open(os.path.join(report_dir, "playlist_missing.txt"), "a", encoding="utf-8") as mf:
                    mf.write(f"{fn}:\n" + "".join(f"  {m}\n" for m in missing))


def apply_plan(root, report_dir):
    plan_csv = os.path.join(report_dir, "plan.csv")
    if not os.path.exists(plan_csv):
        sys.exit("No plan.csv. Run without --apply first.")
    undo_csv = os.path.join(report_dir, "undo.csv")
    if os.path.exists(undo_csv):
        sys.exit("undo.csv already exists, so a plan was applied before. Run --undo first, or move undo.csv away.")
    with open(plan_csv, encoding="utf-8") as fh:
        plan = list(csv.DictReader(fh))
    mapping_abs, moved, skipped = {}, 0, []
    src_dirs = set()
    with open(undo_csv, "w", newline="", encoding="utf-8") as ufh:
        log = csv.writer(ufh)
        log.writerow(["now_at", "was_at"])
        for p in plan:
            src = os.path.normpath(os.path.join(root, p["from"]))
            dst = os.path.normpath(os.path.join(root, p["to"]))
            if not (src.startswith(root + os.sep) and dst.startswith(root + os.sep)):
                skipped.append((p["from"], "outside the music folder"))
                continue
            if p["action"] == "stay" or src == dst:
                mapping_abs[src] = src
                continue
            if not os.path.exists(src):
                skipped.append((p["from"], "not found"))
                continue
            if os.path.exists(dst):
                skipped.append((p["from"], f"target exists: {p['to']}"))
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
            log.writerow([dst, src])
            ufh.flush()
            src_dirs.add(os.path.dirname(src))
            moved += 1
            keeper = p.get("same_song_as")
            mapping_abs[src] = os.path.normpath(os.path.join(root, keeper)) if keeper else dst
        print(f"Moved {moved} songs. Fixing playlists...")
        fix_playlists(root, mapping_abs, report_dir, log)
    # tidy: remove folders the moves left empty (only empty ones)
    for d in sorted(src_dirs, key=len, reverse=True):
        while d.startswith(root + os.sep) and os.path.isdir(d) and not os.listdir(d):
            os.rmdir(d)
            d = os.path.dirname(d)
    if skipped:
        with open(os.path.join(report_dir, "apply_skipped.txt"), "w", encoding="utf-8") as fh:
            fh.write("".join(f"{a}  [{b}]\n" for a, b in skipped))
        print(f"Skipped {len(skipped)} (see apply_skipped.txt).")
    print(f"Done. To put everything back: python3 {os.path.basename(__file__)} {root} --undo")


def undo(root, report_dir):
    undo_csv = os.path.join(report_dir, "undo.csv")
    if not os.path.exists(undo_csv):
        sys.exit("No undo.csv, so there is nothing to undo.")
    with open(undo_csv, encoding="utf-8") as fh:
        rows = list(csv.reader(fh))[1:]
    back = 0
    for now_at, was_at in reversed(rows):
        if now_at == "CREATED":
            if os.path.exists(was_at):
                os.remove(was_at)  # a playlist this script wrote
            continue
        if os.path.exists(now_at) and not os.path.exists(was_at):
            os.makedirs(os.path.dirname(was_at), exist_ok=True)
            os.rename(now_at, was_at)
            back += 1
    for sub in sorted({os.path.dirname(r[0]) for r in rows if r[0] != "CREATED"}, key=len, reverse=True):
        d = sub
        while d.startswith(root + os.sep) and os.path.isdir(d) and not os.listdir(d):
            os.rmdir(d)
            d = os.path.dirname(d)
    os.rename(undo_csv, undo_csv + ".done")
    print(f"Put {back} files back where they were.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--report", default=os.path.expanduser("~/music-report"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--jobs", type=int, default=max(1, os.cpu_count() or 2))
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    report = os.path.abspath(os.path.expanduser(a.report))
    if a.undo:
        undo(root, report)
    elif a.apply:
        apply_plan(root, report)
    else:
        make_plan(root, report, a.jobs)


if __name__ == "__main__":
    main()
