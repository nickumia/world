"""The 5am email, in two parts. PREDICTIONS first: NFL predictions for each
game day, from two days before through the day itself (game totals
over/under, quarterbacks, touchdown scorers; worked out once, two days
ahead, and re-sent from the bucket after that), Powerball picks on draw days (Mon/Wed/Sat) and Florida's evening
picks every day. RESULTS second: how yesterday's NFL predictions did, and last
night's winning numbers with how our picks matched. Then a scoreboard.

Lambda: EventBridge Scheduler invokes lambda_handler every morning.
Event fields (all optional): "date": "YYYY-MM-DD", "force": true (send even if
that date already went out), "dry_run": true (build, don't send or save).
One-off notes, sent by hand (send-note.sh): "note": "text" (blank lines split
paragraphs) with optional "subject"; alone it's a short email of just the
note, and with "with_daily": true it goes on top of that day's email, which
is sent again to everyone.

Local preview, no AWS needed:
    python3 daily.py --date 2026-12-13   # writes .dev-data/preview.html
"""
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import html
import itertools
import json
import logging
import os
import traceback
from email.utils import formataddr

import layout
import lotto
import luck
import nfl
import sources

log = logging.getLogger()
log.setLevel(logging.INFO)

try:
    from zoneinfo import ZoneInfo
    EASTERN = ZoneInfo("America/New_York")
except Exception:  # no tz database: Eastern standard time is close enough
    EASTERN = dt.timezone(dt.timedelta(hours=-5))

POWERBALL_DAYS = {0, 2, 5}  # Mon, Wed, Sat
RED, ORANGE = layout.RED, layout.ORANGE


# ------------------------------------------------------------ storage

class Store:
    """Small JSON documents: in S3 on Lambda, in a folder locally."""

    def __init__(self, bucket=None, folder=None):
        self.bucket, self.folder = bucket, folder
        if bucket:
            import boto3
            self.s3 = boto3.client("s3")

    def get(self, key, default=None):
        try:
            if self.bucket:
                body = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
            else:
                with open(os.path.join(self.folder, key), "rb") as f:
                    body = f.read()
            return json.loads(gzip.decompress(body) if key.endswith(".gz") else body)
        except Exception:
            return default

    def put(self, key, value):
        body = json.dumps(value, default=str, separators=(",", ":")).encode()
        if key.endswith(".gz"):
            body = gzip.compress(body)
        if self.bucket:
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=body)
        else:
            path = os.path.join(self.folder, key)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(body)


def history(store, key, update):
    """Draw history saved in the store, brought up to date by `update(known)`.
    Saves re-reading decades of draws every morning."""
    known = store.get(key)
    if known:
        for d in known:
            d["date"] = dt.date.fromisoformat(d["date"])
    draws = update(known)
    if not known or len(draws) != len(known) or draws[-1] != known[-1]:
        store.put(key, draws)
    return draws


def in_parallel(jobs):
    """Run independent downloads at once; the Lambda is billed while it waits."""
    if not jobs:
        return []   # (a pool of 0 workers is an error: every game already had its line)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(lambda job: job(), jobs))


# ------------------------------------------------------------ dates and small helpers

def long_day(d):
    return f"{d:%A}, {d:%b} {d.day}"


def short_day(d):
    return f"{d:%a}, {d:%b} {d.day}"


def when(d, today):
    """'last night (Tue, Dec 8)', 'tonight', or the day, as seen from today."""
    days = (d - today).days
    if days == -1:
        return f"last night ({short_day(d)})"
    if days == 0:
        return "tonight"
    return short_day(d)


def kickoff(iso):
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(EASTERN)
    return t.strftime("%I:%M %p").lstrip("0").replace(":00", "")


def short(name):
    """'Patrick Mahomes' -> 'P. Mahomes'."""
    first, _, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest else name


def surname(name):
    return name.split(" ", 1)[-1] if " " in name else name


def times(n):
    return f"{n}×"


def plural(n, word):
    return f"{n} {word}{'s' if n != 1 else ''}"


def pm(q):
    """A QB guess with its range folded in: '250 ±25'."""
    half = round((q["high"] - q["low"]) / 2 / 5) * 5
    return f"{q['guess']} ±{half}"


def lean_text(t):
    if not t or t.get("line") is None:
        return "—"
    if t["lean"] is None:
        return "No lean"
    return f"{t['lean'].title()} {t['edge']:+.1f}".replace("-", "−")


# ------------------------------------------------------------ NFL
# Sections are dicts for layout.py plus, for build(): "part" ("predict" or
# "result"), "rank" (order inside the part), "short" (for "Next: ..."),
# "hook" (its headline line, if any) and "subject" (its subject words).

def nfl_scores(store, game, dry_run):
    """Final scores of every earlier week this season, for the game-total
    model. Cached in the store, so each run fetches only the missing weeks."""
    if not game["week"]:
        return []
    key = f"nfl/scores/{game['season']}.json"
    cache = store.get(key) or {}
    if game["postseason"]:
        wanted = [("REG", w) for w in range(1, 19)] + [("POST", w) for w in range(1, game["week"])]
    else:
        wanted = [("REG", w) for w in range(1, game["week"])]
    missing = [k for k in wanted if f"{k[0]}{k[1]}" not in cache]
    if missing:
        fetched = in_parallel([lambda k=k: sources.nfl_week_scores(game["season"], k[1], k[0] == "POST")
                               for k in missing])
        for k, games in zip(missing, fetched, strict=True):
            cache[f"{k[0]}{k[1]}"] = games
        if not dry_run:
            store.put(key, cache)
    return [g for k in wanted for g in cache[f"{k[0]}{k[1]}"]]


def nfl_preview(game_day, today, store, dry_run):
    """Predictions for the games on `game_day`, shown every day from two days
    before through game day. Worked out once (normally two days ahead) and
    saved; later emails re-show the saved ones, so the repeats cost one small
    read and no downloads. A day with no games is saved as [] for the same
    reason."""
    key = f"nfl/guesses/{game_day}.json"
    saved = store.get(key)
    if saved is None:
        saved = nfl_guesses(game_day, store, dry_run)
        if not dry_run:
            store.put(key, saved)
    return nfl_preview_section(saved, game_day, today) if saved else None


def nfl_guesses(game_day, store, dry_run):
    games = sources.nfl_games(game_day)
    if not games:
        return []
    first = games[0]
    rows = sources.nfl_player_weeks(first["season"])
    if first["week"]:
        # Only games before this week (matters when previewing a past date).
        cutoff = (first["postseason"], first["week"] + (18 if first["postseason"] else 0))
        rows = [r for r in rows if (r["season_type"] != "REG", int(r["week"])) < cutoff]
    season = nfl.Season(rows)
    scores = nfl_scores(store, first, dry_run)
    no_line = [g for g in games if g["total"] is None]
    for g, (total, spread) in zip(no_line, in_parallel(
            [lambda g=g: sources.nfl_closing_line(g["id"]) for g in no_line]), strict=True):
        g["total"], g["spread"] = total, spread if g["spread"] is None else g["spread"]
    saved = [nfl.guesses_for(season, game, scores=scores) for game in games]
    # The best lean first, then kickoff order.
    saved.sort(key=lambda g: (-abs((g["total"] or {}).get("edge") or 0)
                              if (g["total"] or {}).get("lean") else 0, g["game"]["kickoff"]))
    return saved


def nfl_preview_section(saved, game_day, today):
    games = [g["game"] for g in saved]
    blocks = []
    game_rows, favs = [], []
    for g in saved:
        game, t = g["game"], g["total"]
        score = f"{t['away_pts']:.0f}–{t['home_pts']:.0f}" if t else "—"
        game_rows.append([f"{game['away']} @ {game['home']}", kickoff(game["kickoff"]),
                          f"{t['line']:g}" if t and t["line"] is not None else "—",
                          f"{t['total']:.1f}" if t else "—", lean_text(t), score])
        pts = nfl.implied_points(game)
        if pts:
            spread = float(game["spread"])
            fav = (f"{game['home']} by {-spread:g}" if spread < 0 else
                   f"{game['away']} by {spread:g}" if spread > 0 else "even")
            favs.append(f"{fav} ({pts[game['away']]:.0f}–{pts[game['home']]:.0f})")
    blocks.append({"t": "table", "label": "Game totals: over or under?", "right": {2, 3, 5},
                   "head": ["Game (ET)", "Kick", "Vegas", "Ours", "Lean", "Our score"], "rows": game_rows})
    if favs:
        blocks.append({"t": "help", "text": "Vegas favorites, with the score Vegas expects (away–home): "
                                            + " · ".join(favs)})
    qbs = [q for g in saved for q in g["qbs"]]
    if qbs:
        blocks.append({"t": "table", "label": "Quarterbacks", "right": {1, 2},
                       "head": ["QB", "Predicted yards", "TD passes (2+)"],
                       "rows": [[f"{short(q['player'])} ({q['team']})", pm(q),
                                 f"{q['tds']:.1f} ({round(q['two_plus'] * 100)}%)" if q.get("tds") is not None
                                 else "—"] for q in qbs]})
    scorers = [f"{g['game']['away']} @ {g['game']['home']}: " +
               " · ".join(f"{surname(t['player'])} {round(t['chance'] * 100)}%" for t in g["tds"])
               for g in saved if g["tds"]]
    if scorers:
        blocks.append({"t": "list", "label": "Anytime touchdown: our top 3 per game", "items": scorers})
    n = len(games)
    leans = [g for g in saved if (g["total"] or {}).get("lean")]
    rel = {0: "today", 1: "tomorrow"}.get((game_day - today).days)
    hook = f"{rel.capitalize() if rel else f'{game_day:%a}'} — {plural(n, 'NFL game')}"
    if leans:
        best = leans[0]
        hook += (f". Best lean: {best['game']['away']}/{best['game']['home']} "
                 f"{best['total']['lean']} {best['total']['line']:g}")
    return {
        "part": "predict", "rank": 0, "day": game_day,
        "title": f"NFL predictions: {game_day:%A}'s {'game' if n == 1 else 'games'}"
                 + (f" ({rel})" if rel else ""),
        "short": f"{game_day:%A}'s NFL predictions",
        "how": "Our total vs. Vegas's (we lean only when 1.5+ points apart), each starting QB's "
               "passing, and the likeliest touchdown scorers.",
        "blocks": blocks, "hook": hook, "subject": f"NFL {game_day:%a}: {plural(n, 'game')}",
    }


def nfl_tiles(t):
    """The NFL season record, for the scoreboard."""
    tiles = []
    if t.get("qb_n"):
        tiles.append((f"{t['qb_in_range']} of {t['qb_n']}", "QB yards in our range",
                      f"{round(100 * t['qb_in_range'] / t['qb_n'])}%. ±25 yards catches about 1 in 4."))
    if t.get("td_picks"):
        tiles.append((f"{t['td_hits']} of {t['td_picks']}", "touchdown picks scored",
                      f"Our percentages said about {t['td_expected']:.0f}."))
    if t.get("qb_td_n"):
        tiles.append((f"{t['qb_td_actual']} / {t['qb_td_pred']:.0f}", "QB TD passes: real / predicted",
                      f"2+ TD games: {t['qb_two_hits']}, we said about {t['qb_two_expected']:.0f}."))
    if t.get("total_n"):
        lean = (f"{t['ou_hits']} of {t['ou_n']}" if t.get("ou_n") else "0 of 0")
        tiles.append((lean, "over/under leans right",
                      f"50% is a coin flip; 52.4% breaks even at standard odds. "
                      f"Our totals miss by {t['total_miss'] / t['total_n']:.1f} points on average."))
    return tiles


def nfl_recap(today, store, dry_run):
    yesterday = today - dt.timedelta(days=1)
    saved = store.get(f"nfl/guesses/{yesterday}.json")
    if not saved:
        return None, None
    finals = {g["id"]: g for g in sources.nfl_games(yesterday) if g["status"] == "STATUS_FINAL"}
    ids = list(finals)
    boxes = dict(zip(ids, in_parallel([lambda i=i: sources.nfl_box(i) for i in ids]), strict=True)) if ids else {}
    results = nfl.score(saved, boxes, finals)
    record = store.get("nfl/record.json") or {"totals": None, "dates": []}
    if results and str(yesterday) not in record["dates"]:  # count each game day once
        record = {"totals": nfl.add_to_record(record["totals"], results),
                  "dates": record["dates"] + [str(yesterday)]}
        if not dry_run:
            store.put("nfl/record.json", record)
    if not results:
        return None, record
    blocks = []
    rows = []
    mark = {"hit": "✓", "miss": "✗", "push": "push", None: "—"}
    for r in results:
        g, t = finals[r["game"]["id"]], r.get("total")
        rows.append([f"{g['away']} {g['away_score']}, {g['home']} {g['home_score']}",
                     t["actual"] if t else int(g["away_score"]) + int(g["home_score"]),
                     f"{t['line']:g}" if t and t["line"] is not None else "—",
                     lean_text(t), mark[t["result"]] if t else "—"])
    blocks.append({"t": "table", "label": "Finals and game totals", "right": {1, 2},
                   "head": ["Final", "Total", "Vegas", "Our lean", ""], "rows": rows})
    qbs = [q for r in results for q in r["qbs"]]
    played = [q for q in qbs if q["actual"] is not None]
    benched = [short(q["player"]) for q in qbs if q["actual"] is None]
    if played:
        blocks.append({"t": "table", "label": "Quarterbacks", "right": {1, 2, 3},
                       "help": f"Didn't start, so not counted: {', '.join(benched)}" if benched else None,
                       "head": ["QB", "Predicted", "Threw", "TD passes", ""],
                       "rows": [[f"{short(q['player'])} ({q['team']})", pm(q), q["actual"],
                                 f"{q['tds']:.1f} → {q['actual_tds']}" if q.get("tds") is not None
                                 and q.get("actual_tds") is not None else "—",
                                 "✓" if q["in_range"] else "✗"] for q in played]})
    picks = [x for r in results for x in r["tds"]]
    hits = sorted((x for x in picks if x["scored"]), key=lambda x: -x["chance"])
    if picks:
        text = (", ".join(f"{short(x['player'])} ({round(x['chance'] * 100)}%)" for x in hits)
                if hits else "none")
        blocks.append({"t": "list", "label": f"Touchdown picks that scored: {len(hits)} of {len(picks)}",
                       "items": [text]})
    in_range = sum(q["in_range"] for q in played)
    leans = [r["total"] for r in results if r.get("total") and r["total"]["result"] in ("hit", "miss")]
    hook = f"{yesterday:%A}'s {'game' if len(results) == 1 else 'games'} — {in_range} of {len(played)} QBs in range"
    if leans:
        hook += f", leans {sum(t['result'] == 'hit' for t in leans)} of {len(leans)}"
    return {
        "part": "result", "rank": 0,
        "title": "NFL results: how our predictions did",
        "short": f"how {yesterday:%A}'s NFL predictions did",
        "how": "Each final next to what we predicted: ✓ right, ✗ wrong; a push or no lean doesn't count.",
        "blocks": blocks, "hook": hook, "subject": "NFL results",
    }, record


# ------------------------------------------------------------ lottery

def pick_tile(game, rec, expected, unit):
    """One game's pick record, for the scoreboard."""
    if not rec["draws"]:
        return ("new", f"{game} picks", "The record starts with tonight's draw.")
    avg = rec["matched"] / rec["draws"]
    extra = f" Red ball right {rec['red_hits']}×." if rec.get("red_hits") else ""
    return (f"{avg:.2f}", f"{game}: {unit} right per draw",
            f"Over {plural(rec['draws'], 'draw')}; random averages {expected:.2f}. Best: {rec['best']}.{extra}")


def update_picks(store, key, draws, matches, pick, pick_day, dry_run, after=None):
    """Score saved picks against the draws that have happened, save the new
    pick for `pick_day` (None: no pick today). Returns the record."""
    rec = store.get(key) or lotto.new_record()
    for day, old, draw, m in lotto.score_picks(rec, draws, matches):
        rec["last"] = {"date": day, "pick": old, "matched": m}
        if after:
            after(rec, old, draw)
    if pick_day:
        rec["pending"][str(pick_day)] = pick
    if not dry_run:
        store.put(key, rec)
    return rec


def result_line(game, last, expected, today, numbers, pick_entry, digits=False,
                special=None, special_pick=None, extra=None):
    """The latest draw on one line, with our pick for it (matches in green)."""
    note = None
    if last["date"] < expected:
        note = f"{long_day(expected)}'s numbers weren't posted yet at 5 AM; these are the latest."
    if extra:
        note = f"{note} {extra}" if note else extra
    b = {"t": "result", "game": game, "when": when(last["date"], today), "numbers": numbers,
         "digits": digits, "special": special, "note": note, "got": 0}
    if pick_entry and pick_entry["date"] == str(last["date"]):
        pick = pick_entry["pick"]
        if digits:  # right digit in the right spot
            b["marks"] = b["pick_marks"] = [p == d for p, d in zip(pick, numbers, strict=False)]
        else:
            b["marks"] = [n in pick for n in numbers]
            b["pick_marks"] = [n in numbers for n in pick]
        hit_special = bool(special) and special_pick is not None and special_pick == special[1]
        b.update(pick=pick, pick_special=special_pick, special_mark=hit_special,
                 got=sum(b["pick_marks"]) + hit_special)
    return b


def last_powerball_day(today):
    """The most recent draw day before `today`."""
    d = today - dt.timedelta(days=1)
    while d.weekday() not in POWERBALL_DAYS:
        d -= dt.timedelta(days=1)
    return d


def next_powerball_day(today):
    d = today
    while d.weekday() not in POWERBALL_DAYS:
        d += dt.timedelta(days=1)
    return d


def powerball(today, store, dry_run):
    """Returns {"predict": section or None, "results": [result lines], "tiles"}.
    Draw days (Mon/Wed/Sat): our pick for tonight. Every day it runs: the
    latest drawing and how our pick for it did."""
    draws = [d for d in history(store, "history/powerball.json.gz", sources.powerball) if d["date"] < today]
    draw_day = today.weekday() in POWERBALL_DAYS
    w = lotto.pool_stats(draws, "white", range(1, 70), top=5)
    red = lotto.single_stats(draws, "red", range(1, 27), top=3)
    rng = luck.today_rng("Powerball", today)
    avoid = draws[-1]["white"] + [n for n, _ in w["most_lately"]]
    pick = {"white": luck.unpopular_pick(rng, 69, 5, avoid, high=2), "red": rng.randint(1, 26)}

    def red_hit(rec, old, draw):
        rec["red_hits"] = rec.get("red_hits", 0) + (old["red"] == draw["red"])
        rec["last"]["red"] = old["red"] == draw["red"]

    rec = update_picks(store, "picks/powerball.json", draws,
                       lambda p, d: lotto.pool_matches(p["white"], d["white"]),
                       pick, today if draw_day else None, dry_run, after=red_hit)
    last = draws[-1]
    saved = rec.get("last")
    entry = {"date": saved["date"], "pick": saved["pick"]["white"]} if saved else None
    mult = f"Power Play {last['multiplier']}x." if last.get("multiplier") else None
    results = [result_line("Powerball", last, last_powerball_day(today), today, last["white"], entry,
                           special=("Powerball", last["red"], RED),
                           special_pick=saved["pick"]["red"] if saved else None, extra=mult)]
    out = {"predict": None, "results": results, "tiles": [pick_tile("Powerball", rec, 25 / 69, "white balls")]}
    if not draw_day:
        nxt = next_powerball_day(today)
        results[0]["note"] = ((results[0]["note"] + " ") if results[0]["note"] else "") + \
            f"Next drawing: {long_day(nxt)}."
        return out
    out["predict"] = {
        "part": "predict", "rank": 1,
        "title": "Powerball: our pick for tonight",
        "short": "tonight's Powerball pick",
        "how": "Drawing tonight at 10:59 PM ET. Random, but a pick fewer people play, so a win is less "
               "likely to be shared.",
        "blocks": [
            {"t": "draw", "label": None, "numbers": pick["white"], "pick": True,
             "special": ("Powerball", pick["red"], RED)},
            {"t": "notes", "label": "Why these numbers",
             "items": list(zip(pick["white"], luck.pool_notes(draws, today, "white", pick["white"], 69, 5),
                               [None] * 5, strict=True)) +
                      [(pick["red"], luck.pick_notes([luck.coincidence(
                          draws, today, lambda d: d["red"] == pick["red"], 1 / 26)])[0], RED)]},
            {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in w["most_lately"]],
             "help": f"Last 100 drawings; a typical number comes up about {w['typical_lately']:.0f} times."},
            {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in w["overdue"]],
             "help": f"A number usually comes up about every {w['typical_wait']:.0f} drawings."},
            {"t": "chips", "label": "Red ball, hot lately", "colour": RED,
             "items": [(n, times(c)) for n, c in red["most_lately"]],
             "help": f"Last 100 drawings; a typical red ball: about {red['typical_lately']:.0f} times."},
        ],
        "subject": "Powerball tonight", "hook": "Powerball tonight",
    }
    return out


FLORIDA = {"Fantasy 5": "fantasy5", "Pick 3": "pick3", "Pick 4": "pick4"}


def florida(today, store, dry_run):
    """Returns {"predict": section, "results": [result lines], "tiles"}:
    tonight's evening picks, and last night's numbers with how our picks did."""
    loaded = dict(zip(FLORIDA, in_parallel([
        lambda g=g: history(store, f"history/{FLORIDA[g]}.json.gz",
                            lambda known: sources.florida_evening(g, known))
        for g in FLORIDA]), strict=True))
    yesterday = today - dt.timedelta(days=1)
    cards, results, tiles = [], [], []
    spots = ["1st", "2nd", "3rd", "4th"]
    for game, slug in FLORIDA.items():
        draws = [d for d in loaded[game] if d["date"] < today]
        digits = game != "Fantasy 5"
        rng = luck.today_rng(game, today)
        if digits:
            width = len(draws[-1]["numbers"])
            stats = lotto.digit_stats(draws)
            total = luck.date_digits(today.day, width)
            pick = luck.digits_adding_to(rng, total, width)
            rec = update_picks(store, f"picks/{slug}.json", draws,
                               lambda p, d: lotto.digit_matches(p, d["numbers"]), pick, today, dry_run)
            tiles.append(pick_tile(game, rec, width / 10, "digits"))
        else:
            stats = lotto.pool_stats(draws, "numbers", range(1, 37), top=5)
            avoid = draws[-1]["numbers"] + [n for n, _ in stats["most_lately"]]
            pick = luck.unpopular_pick(rng, 36, 5, avoid, high=1)
            rec = update_picks(store, f"picks/{slug}.json", draws,
                               lambda p, d: lotto.pool_matches(p, d["numbers"]), pick, today, dry_run)
            tiles.append(pick_tile(game, rec, 25 / 36, "numbers"))
        last = draws[-1]
        numbers = last["numbers"] if digits else sorted(last["numbers"])
        fireball = ("Fireball", last["fireball"], ORANGE) if digits and last.get("fireball") is not None else None
        results.append(result_line(game, last, yesterday, today, numbers, rec.get("last"),
                                   digits=digits, special=fireball))
        blocks = [{"t": "draw", "label": None, "numbers": pick, "digits": digits, "pick": True}]
        if digits:
            blocks += [
                {"t": "notes", "label": "Why these digits", "digits": True,
                 "items": [(None, luck.date_sum_note(draws, today, total, game), None)] +
                          [(g, note, None) for g, note in zip(pick, luck.digit_notes(draws, today, pick), strict=True)]},
                {"t": "table", "label": "Each spot, last 100 evening draws",
                 "help": f"A typical digit comes up about {stats['typical_lately']:.0f} times in 100.",
                 "head": ["Spot", "Hot digit", "Overdue digit"],
                 "rows": [[spots[i], f"{p['hot'][0]}  ({times(p['hot'][1])})",
                           f"{p['overdue'][0]}  ({p['overdue'][1]} draws)"] for i, p in enumerate(stats["spots"])]},
            ]
        else:
            blocks += [
                {"t": "notes", "label": "Why these numbers",
                 "items": [(n, note, None) for n, note in
                           zip(pick, luck.pool_notes(draws, today, "numbers", pick, 36, 5), strict=True)]},
                {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in stats["most_lately"]],
                 "help": f"Last 100 evening draws; a typical number: about {stats['typical_lately']:.0f} times."},
                {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in stats["overdue"]],
                 "help": f"A number usually comes up about every {stats['typical_wait']:.0f} draws."},
            ]
        cards.append({"t": "card", "title": game, "blocks": blocks})
    return {
        "predict": {
            "part": "predict", "rank": 2,
            "title": "Florida: our picks for tonight",
            "short": "tonight's Florida picks",
            "how": "Evening draws tonight. Random picks, each with a true coincidence from past draws.",
            "blocks": cards, "hook": None, "subject": None,
        },
        "results": results, "tiles": tiles,
    }


# ------------------------------------------------------------ the email

SUBJECT_TAG = "nickumia's Picks"
SIGNOFF = "Made with love (and math) by nickumia."
FOOTER = [
    "How the lottery picks work: every number has the same chance every draw. We tested hot, "
    "cold and overdue numbers, dates, anniversaries, the moon, the markets and the news on every "
    "past draw, and nothing beats chance. So the picks are random. Powerball and Fantasy 5 picks "
    "are chosen to be ones fewer people play (numbers above 31, since lots of people play "
    "birthdays; no runs like 7-8-9; almost nothing from the last draw or the hot list): they win "
    "just as often, but a win is less likely to be shared. Pick 3 and Pick 4 pay fixed prizes, so "
    "their digits just add up to the date, for fun. The notes beside each number are true "
    "coincidences from past draws. Every pick is checked against the real draw.",
    "How the NFL predictions work: simple math from this season's game-by-game stats and the "
    "Vegas line, made two days early, so they don't know about late injuries or weather. "
    "Quarterbacks: whoever started last game; the real yards land within ±25 of our number "
    "about 1 time in 4 (a tight range: the typical miss is about 50 yards), and touchdown passes come with the chance of 2 or more. Touchdown "
    "scorers: each player's chance to score at least once (50% is a coin flip). Game totals: "
    "points scored and allowed by each team; we lean over or under only when we're 1.5+ points "
    "from Vegas. In testing on this season's games, those leans were right 49% of the time, a "
    "coin flip, so treat them as for fun.",
    "Reading the results: green numbers and ✓ were right. Pushes and games with no lean don't "
    "count. The scoreboard at the end keeps the running record for everything.",
]
NFL_DAYS_AHEAD = 2  # football predictions first go out two days before the games...
NFL_STEPS = ("NFL today", "NFL tomorrow", "NFL ahead")[:NFL_DAYS_AHEAD + 1]   # ...and every day until then


def fit(pieces, limit=90):
    """Join headline pieces with '. ', dropping trailing ones past `limit`."""
    pieces = [p for p in pieces if p]
    while pieces and len(". ".join(pieces)) > limit:
        pieces.pop()
    return ". ".join(pieces)


def build(today, store, dry_run=False):
    """Returns (subject, headline, parts, problems)."""
    yesterday = today - dt.timedelta(days=1)
    steps = [("Florida", lambda: florida(today, store, dry_run))]
    if today.weekday() in POWERBALL_DAYS or yesterday.weekday() in POWERBALL_DAYS:
        steps.append(("Powerball", lambda: powerball(today, store, dry_run)))
    steps.append(("NFL results", lambda: nfl_recap(today, store, dry_run)))
    # Each game day's predictions show from two days before through the day;
    # saved ones are re-shown, and a missed day is worked out when it's next seen.
    for k, name in enumerate(NFL_STEPS):
        steps.append((name, lambda d=today + dt.timedelta(days=k): nfl_preview(d, today, store, dry_run)))

    def attempt(step):
        name, run = step
        try:
            return name, run(), None
        except Exception:
            log.error("%s failed:\n%s", name, traceback.format_exc())
            return name, None, name

    ran = in_parallel([lambda s=s: attempt(s) for s in steps])
    problems = [p for _, _, p in ran if p]
    out = {name: value for name, value, _ in ran}

    predict, result, lottery_results, tiles = [], [], [], []
    for name in NFL_STEPS:
        if out.get(name):
            predict.append(out[name])
    nfl_record = None
    if out.get("NFL results") is not None:
        section, nfl_record = out["NFL results"]
        if section:
            result.append(section)
    for name in ("Powerball", "Florida"):
        lot = out.get(name)
        if lot:
            if lot["predict"]:
                predict.append(lot["predict"])
            lottery_results += lot["results"]
            tiles += lot["tiles"]
    if lottery_results:
        lottery_results.sort(key=lambda b: -b["got"])  # best match first
        best = lottery_results[0]
        result.append({
            "part": "result", "rank": 1,
            "title": "Lottery results: last night's numbers",
            "short": "last night's lottery numbers",
            "how": "Winning numbers, with our pick under each; green numbers were right.",
            "blocks": lottery_results,
            "hook": f"{best['game']}: our pick matched {best['got']}" if best["got"] else None,
        })
    if problems:
        result.append({"part": "result", "rank": 9, "title": "Missing today", "short": "what's missing",
                       "blocks": [{"t": "help", "text": "Couldn't get: " + ", ".join(problems) +
                                   ". It should be back tomorrow."}]})
    predict.sort(key=lambda s: s["rank"])
    result.sort(key=lambda s: s["rank"])

    # The scoreboard: every running record, at the end.
    nfl_record = nfl_record or store.get("nfl/record.json")
    nfl_t = nfl.add_to_record((nfl_record or {}).get("totals"), []) if nfl_record else None
    score_tiles = (nfl_tiles(nfl_t) if nfl_t else []) + tiles
    score = [{"title": "Scoreboard", "short": "the scoreboard",
              "how": "How every prediction has done so far.",
              "blocks": [{"t": "tiles", "items": score_tiles}]}] if score_tiles else []

    # Bands, with the days they're about.
    nfl_days = sorted({s["day"] for s in predict if s.get("day")})
    pieces = [f"NFL for {short_day(d)}" for d in nfl_days]
    if any(not s.get("day") for s in predict):
        pieces.append(f"lottery for tonight ({short_day(today)})")
    parts = []
    if predict:
        parts.append({"kind": "predict", "label": "Predictions · " + " · ".join(pieces), "sections": predict})
    if result:
        parts.append({"kind": "result", "label": f"Results · from last night ({short_day(yesterday)})",
                      "sections": result})
    if score:
        parts.append({"kind": "score", "label": "Scoreboard · how our predictions are doing", "sections": score})

    # "Next: ..." at the end of each section.
    ordered = [s for p in parts for s in p["sections"]]
    for s, nxt in itertools.pairwise(ordered):
        s["next"] = f"Next: {nxt['short']}"

    # Headline: one line per part, the most useful thing in it.
    headline = []
    nfl_hooks = [s["hook"] for s in predict if s.get("day")]
    lottery = [s for s in predict if not s.get("day")]
    if lottery:
        powerball_tonight = any(s.get("subject") == "Powerball tonight" for s in lottery)
        nfl_hooks.append("Powerball + Florida picks for tonight" if powerball_tonight
                         else "Florida picks for tonight")
    pred_line = fit(nfl_hooks)
    if pred_line:
        headline.append(("Predictions", pred_line + "."))
    res_line = fit([s.get("hook") for s in result], limit=86)
    if res_line:
        headline.append(("Results", res_line + " ↓"))
    if nfl_t and nfl_t.get("qb_n"):
        headline.append(("Scoreboard", f"{nfl_t['qb_in_range']} of {nfl_t['qb_n']} QBs in range "
                                       f"this season ↓"))

    # Subject: the fixed tag, then what's in it, predictions first; the
    # results only if they fit in about 60 characters (phones cut the rest).
    words = [s["subject"] for s in predict if s.get("subject")] or ["Florida picks tonight"]
    subject = f"{SUBJECT_TAG} · " + " + ".join(words)
    done = "NFL results" if any(s.get("subject") == "NFL results" for s in result) else "lottery results"
    if len(subject) + len(done) + 3 <= 60:
        subject += f" · {done}"
    return subject, headline, parts, problems


def render(subject, headline, parts, footer=FOOTER):
    return (layout.render_text(subject, headline, parts, footer, SIGNOFF),
            layout.render_html(subject, headline, parts, footer, SIGNOFF))


def note_part(text, title):
    paras = [" ".join(p.split()) for p in str(text).split("\n\n") if p.strip()]
    if not paras:
        raise ValueError("the note is empty")
    return {"kind": "note", "label": "A note from nickumia",
            "sections": [{"title": title, "blocks": [{"t": "para", "text": p} for p in paras]}]}


def send_note(event, today, store, dry_run):
    """A one-off message (see the event fields at the top). Never touches the
    daily sent/ marker, so it can't stop or repeat the 5am email."""
    title = (event.get("subject") or "").strip()
    if event.get("with_daily"):
        subject, headline, parts, problems = build(today, store, dry_run)
        parts = [note_part(event["note"], title or "Before today's numbers")] + parts
        footer = FOOTER
    else:
        subject, headline, problems = f"{SUBJECT_TAG} · {title or 'A quick note'}", [], []
        parts, footer = [note_part(event["note"], title or "A quick note")], []
    text, html_body = render(subject, headline, parts, footer)
    if dry_run:
        return {"subject": subject, "from": sender(), "text": text, "problems": problems}
    sent_now, failed = send(subject, text, html_body)
    log.info("sent note %r to %d, failed %d", subject, len(sent_now), len(failed))
    if failed:
        raise RuntimeError(f"{len(failed)} recipient(s) failed: {', '.join(failed)}")
    return {"sent": True, "subject": subject, "problems": problems}


def recipient_key(address):
    """Stands in for an address in the bucket and the logs, which never hold one."""
    return hashlib.sha256(address.strip().lower().encode()).hexdigest()[:12]


def sender():
    """'"nickumia's Picks" <numbers@setsunaya.com>': a name he recognizes."""
    name = os.environ.get("SENDER_NAME")
    return formataddr((name, os.environ["SENDER"])) if name else os.environ["SENDER"]


def send(subject, text, html_body, skip=()):
    """Send to each recipient on its own, so one bad address (say, not yet
    verified while SES is in its sandbox) doesn't stop the others.
    Returns the keys that got it and the keys that failed."""
    import boto3
    from botocore.exceptions import ClientError
    ses = boto3.client("sesv2")
    done, failed = [], []
    for to in [a.strip() for a in os.environ["RECIPIENTS"].split(",") if a.strip()]:
        key = recipient_key(to)
        if key in skip:
            continue
        try:
            extra = {"ReplyToAddresses": [os.environ["REPLY_TO"]]} if os.environ.get("REPLY_TO") else {}
            ses.send_email(
                FromEmailAddress=sender(),
                **extra,
                Destination={"ToAddresses": [to]},  # one at a time: nobody sees the others
                Content={"Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": text, "Charset": "UTF-8"},
                             "Html": {"Data": html_body, "Charset": "UTF-8"}},
                }},
            )
            done.append(key)
        except ClientError as err:
            # The error message repeats the address, so log only its code.
            log.error("send to recipient %s failed: %s", key, err.response["Error"]["Code"])
            failed.append(key)
    return done, failed


def lambda_handler(event, context):
    event = event or {}
    today = dt.date.fromisoformat(event["date"]) if event.get("date") else dt.datetime.now(EASTERN).date()
    dry_run = bool(event.get("dry_run"))
    store = Store(bucket=os.environ["BUCKET"])
    if event.get("note"):
        return send_note(event, today, store, dry_run)
    marker = f"sent/{today}.json"
    # Who already has today's email, so a retry only goes to the rest.
    done = [] if event.get("force") else (store.get(marker) or {}).get("done", [])
    expected = {recipient_key(a) for a in os.environ["RECIPIENTS"].split(",") if a.strip()}
    if not dry_run and expected <= set(done):
        log.info("already sent for %s", today)
        return {"sent": False, "reason": "already sent"}
    subject, headline, parts, problems = build(today, store, dry_run)
    text, html_body = render(subject, headline, parts)
    if dry_run:
        return {"subject": subject, "from": sender(), "text": text, "problems": problems}
    sent_now, failed = send(subject, text, html_body, skip=set(done))
    done += sent_now
    store.put(marker, {"subject": subject, "problems": problems, "done": done,
                       "at": dt.datetime.now(dt.timezone.utc).isoformat()})
    # Gmail clips anything over about 102 KB behind a "[Message clipped]" link.
    log.info("sent %r (%d KB) to %d, failed %d, problems: %s",
             subject, len(html_body) // 1024, len(sent_now), len(failed), problems)
    if failed:
        # Fail the run so it shows as an error; the retry skips whoever got it.
        raise RuntimeError(f"{len(failed)} recipient(s) failed: {', '.join(failed)}")
    return {"sent": True, "subject": subject, "problems": problems}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Preview the daily email locally (never sends).")
    parser.add_argument("--date", help="YYYY-MM-DD, default today (Eastern)")
    parser.add_argument("--out", default=".dev-data/preview.html")
    parser.add_argument("--data", default=".dev-data", help="folder standing in for the S3 bucket")
    args = parser.parse_args()
    day = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(EASTERN).date()
    subj, headline, parts, _ = build(day, Store(folder=args.data))
    text, page = render(subj, headline, parts)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        f.write("<!doctype html><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                f"<title>{html.escape(subj)}</title>" + page)
    print(text)
