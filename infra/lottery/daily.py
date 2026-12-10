"""The 5am email. Every day: Florida's evening draws (last night's numbers,
how our picks did, picks for tonight). Powerball on draw days (Mon/Wed/Sat:
picks for tonight) and the morning after (the numbers, how the picks did).
NFL guesses two days before each game day, and how they did the morning after.

Lambda: EventBridge Scheduler invokes lambda_handler every morning.
Event fields (all optional): "date": "YYYY-MM-DD", "force": true (send even if
that date already went out), "dry_run": true (build, don't send or save).

Local preview, no AWS needed:
    python3 daily.py --date 2026-12-13   # writes .dev-data/preview.html
"""
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import html
import json
import logging
import os
import traceback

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
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(lambda job: job(), jobs))


# ------------------------------------------------------------ dates
# Every result and pick says plainly which day it belongs to: "Last night ·
# Tuesday, Dec 8", "Tonight · Wednesday, Dec 9", "Sunday, Dec 13 · in 4 days".

def long_day(d):
    return f"{d:%A}, {d:%b} {d.day}"


def short_day(d):
    return f"{d:%a}, {d:%b} {d.day}"


def when(d, today, night=True):
    """The day `d` as seen from `today`'s email. `night` for evening draws
    ("Last night", "Tonight"); otherwise "Yesterday", "Today"."""
    days = (d - today).days
    near = {-1: "Last night" if night else "Yesterday", 0: "Tonight" if night else "Today",
            1: "Tomorrow"}
    if days in near:
        return f"{near[days]} · {long_day(d)}"
    if days < 0:
        return long_day(d)
    return f"{long_day(d)} · in {days} days"


def tone(d, today):
    """Colour of a date label: grey for what happened, green for today,
    blue for what's coming."""
    return "past" if d < today else "today" if d == today else "ahead"


def kickoff(iso):
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(EASTERN)
    return t.strftime("%I:%M %p").lstrip("0")


def short(name):
    """'Patrick Mahomes' -> 'P. Mahomes'."""
    first, _, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest else name


def times(n):
    return f"{n}×"


# ------------------------------------------------------------ sections
# Each returns a section for layout.py, or None:
#   {"title", "when": (label, tone), "how", "blocks",
#    "agenda": [(date, line, night)]}   its lines in the "In today's email" box

def nfl_preview(game_day, today, store, dry_run):
    """Guesses for the games on `game_day` (two days ahead, so he has them
    before the weekend)."""
    games = sources.nfl_games(game_day)
    if not games:
        return None
    first = games[0]
    rows = sources.nfl_player_weeks(first["season"])
    if first["week"]:
        # Only games before this week (matters when previewing a past date).
        cutoff = (first["postseason"], first["week"] + (18 if first["postseason"] else 0))
        rows = [r for r in rows if (r["season_type"] != "REG", int(r["week"])) < cutoff]
    season = nfl.Season(rows)
    blocks, saved = [], []
    for game in sorted(games, key=lambda g: g["kickoff"]):
        g = nfl.guesses_for(season, game)
        saved.append(g)
        lines = [f"{short_day(game_day)} · {kickoff(game['kickoff'])} ET"]
        pts = nfl.implied_points(game)
        if pts:
            spread = float(game["spread"])
            fav, by = (game["home"], -spread) if spread < 0 else (game["away"], spread)
            lines.append((f"Vegas favors {fav} by {by:g}" if by else "Vegas: even game") +
                         f" · expected score {game['away']} {pts[game['away']]:g}, "
                         f"{game['home']} {pts[game['home']]:g}")
        inner = []
        if g["qbs"]:
            inner.append({"t": "table", "head": ["Quarterback", "Our guess", "Likely range"], "right": {1, 2},
                          "rows": [[f"{q['player']} ({q['team']})", f"{q['guess']} yds",
                                    f"{q['low']}–{q['high']}"] for q in g["qbs"]]})
        if g["tds"]:
            inner.append({"t": "bars", "label": "Most likely to score a touchdown",
                          "items": [(f"{t['player']} ({t['team']})", round(t["chance"] * 100))
                                    for t in g["tds"]]})
        if len(lines) > 1:
            inner.insert(0, {"t": "help", "text": lines[1]})
        blocks.append({"t": "card", "title": f"{game['away']} at {game['home']}", "sub": lines[0],
                       "blocks": inner})
    if not dry_run:
        store.put(f"nfl/guesses/{game_day}.json", saved)
    n = len(games)
    plural = "s" if n != 1 else ""
    return {
        "title": f"NFL: {game_day:%A}'s game{plural}",
        "games": n,
        "when": (when(game_day, today, night=False), tone(game_day, today)),
        "agenda": [(game_day, f"NFL: our guesses for {n} game{plural}", False)],
        "how": "Our guess is how many passing yards we expect from each starting quarterback "
               "(whoever started his team's last game). The real number should land inside the "
               "likely range about half the time. The touchdown bars show each player's chance "
               "to score at least once: 50% is a coin flip. These are made two days early, so "
               "check for injuries before the game.",
        "blocks": blocks,
    }


def nfl_recap(today, store, dry_run):
    yesterday = today - dt.timedelta(days=1)
    saved = store.get(f"nfl/guesses/{yesterday}.json")
    if not saved:
        return None
    finals = {g["id"]: g for g in sources.nfl_games(yesterday) if g["status"] == "STATUS_FINAL"}
    ids = list(finals)
    boxes = dict(zip(ids, in_parallel([lambda i=i: sources.nfl_box(i) for i in ids]))) if ids else {}
    results = nfl.score(saved, boxes)
    if not results:
        return None
    record = store.get("nfl/record.json") or {"totals": None, "dates": []}
    if str(yesterday) not in record["dates"]:  # count each game day once
        record = {"totals": nfl.add_to_record(record["totals"], results),
                  "dates": record["dates"] + [str(yesterday)]}
        if not dry_run:
            store.put("nfl/record.json", record)
    blocks = []
    scores = []
    for r in results:
        g = finals[r["game"]["id"]]
        scores.append(f"{g['away']} {g['away_score']}, {g['home']} {g['home_score']}")
    blocks.append({"t": "help", "text": "Final scores: " + " · ".join(scores)})
    qbs = [q for r in results for q in r["qbs"]]
    played = [q for q in qbs if q["actual"] is not None]
    benched = [short(q["player"]) for q in qbs if q["actual"] is None]
    if played:
        blocks.append({"t": "table", "label": "Quarterbacks", "right": {1, 2},
                       "help": f"Not counted (didn't start): {', '.join(benched)}." if benched else None,
                       "head": ["Player", "Guess (range)", "Threw", "Result"],
                       "rows": [[f"{short(q['player'])} ({q['team']})", f"{q['guess']} ({q['low']}–{q['high']})",
                                 q["actual"], "✓ in range" if q["in_range"] else "✗ missed"] for q in played]})
    picks = [x for r in results for x in r["tds"]]
    hits = [x for x in picks if x["scored"]]
    if hits:
        blocks.append({"t": "table", "label": f"Touchdown picks that scored ({len(hits)} of {len(picks)})",
                       "help": f"The other {len(picks) - len(hits)} picks didn't score.", "right": {1},
                       "head": ["Player", "Our chance"],
                       "rows": [[f"{short(x['player'])} ({x['team']})", f"{round(x['chance'] * 100)}%"]
                                for x in sorted(hits, key=lambda x: -x["chance"])]})
    elif picks:
        blocks.append({"t": "help", "text": f"None of the {len(picks)} touchdown picks scored."})
    t = record["totals"]
    tiles = []
    if t.get("qb_n"):
        tiles.append((f"{t['qb_in_range']} of {t['qb_n']}", "QB guesses landed in the range",
                      f"{round(100 * t['qb_in_range'] / t['qb_n'])}%. Goal: about half."))
    if t.get("td_picks"):
        tiles.append((f"{t['td_hits']} of {t['td_picks']}", "touchdown picks scored",
                      f"Our percentages predicted about {t['td_expected']:.0f}."))
    if tiles:
        blocks += [{"t": "label", "text": "Season so far"}, {"t": "tiles", "items": tiles}]
    n = len(results)
    return {
        "title": "NFL: how our guesses did",
        "when": (when(yesterday, today, night=False), "past"),
        "agenda": [(yesterday, f"NFL: how our guesses did ({n} game{'s' if n != 1 else ''})", False)],
        "how": "Each quarterback's guess next to what he actually threw, and which touchdown picks "
               "scored. Season so far: if the guesses are any good, about half the quarterbacks "
               "land in their range, and the touchdowns come close to what our percentages said.",
        "blocks": blocks,
    }


def record_line(rec, expected, unit="numbers"):
    """How the picks have done so far, next to what random picks average."""
    if not rec["draws"]:
        return "Our picks are new: the record starts with tonight's draw."
    avg = rec["matched"] / rec["draws"]
    return (f"Our picks so far: {avg:.2f} {unit} right per draw over {rec['draws']} draw"
            f"{'s' if rec['draws'] != 1 else ''} (random picks average {expected:.2f}). "
            f"Best: {rec['best']}.")


def latest_draw(draws, expected, today, game):
    """The newest draw, plus a note if the one he's expecting isn't posted yet."""
    last = draws[-1]
    note = None
    if last["date"] < expected:
        note = (f"{game} numbers for {long_day(expected)} weren't posted yet at 5 AM. "
                f"These are the most recent ones.")
    return last, note


def result_card(game, last, note, today, numbers, pick_entry, digits=False,
                special=None, special_pick=None, extra=None):
    """Winning numbers for the latest draw, with our pick under it (matches
    filled in green) when we had one for that draw."""
    blocks = []
    if note:
        blocks.append({"t": "help", "text": note})
    if pick_entry and pick_entry["date"] == str(last["date"]):
        pick = pick_entry["pick"]
        if digits:  # right digit in the right spot
            win_marks = pick_marks = [p == d for p, d in zip(pick, numbers)]
        else:
            win_marks = [n in pick for n in numbers]
            pick_marks = [n in numbers for n in pick]
        hit_special = bool(special) and special_pick is not None and special_pick == special[1]
        blocks.append({"t": "draw", "label": "Winning numbers", "numbers": numbers,
                       "digits": digits, "special": special, "note": extra,
                       "marks": win_marks, "special_mark": hit_special})
        got = sum(pick_marks) + hit_special
        blocks.append({"t": "draw", "label": f"Our pick ({got} right)", "numbers": pick, "digits": digits,
                       "marks": pick_marks, "pick": True,
                       "special": (special[0], special_pick, special[2]) if special_pick is not None else None,
                       "special_mark": hit_special})
    else:
        blocks.append({"t": "draw", "label": "Winning numbers", "numbers": numbers, "digits": digits,
                       "special": special, "note": extra})
    return {"t": "card", "title": game, "when": (when(last["date"], today), "past"), "blocks": blocks}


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
    """Draw days: last draw, our picks for tonight, what's been coming up.
    The morning after a draw: just the numbers and how our picks did."""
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
    last, note = latest_draw(draws, last_powerball_day(today), today, "Powerball")
    saved = rec.get("last")
    entry = {"date": saved["date"], "pick": saved["pick"]["white"]} if saved else None
    mult = f"Power Play {last['multiplier']}x" if last.get("multiplier") else None
    blocks = [result_card("Powerball", last, note, today, last["white"], entry,
                          special=("Powerball", last["red"], RED),
                          special_pick=saved["pick"]["red"] if saved else None, extra=mult)]
    record = record_line(rec, 25 / 69, "white balls")
    if rec.get("red_hits"):
        record += f" Red ball right {rec['red_hits']} time{'s' if rec['red_hits'] != 1 else ''}."
    if not draw_day:
        nxt = next_powerball_day(today)
        blocks.append({"t": "help", "text": f"{record} Next drawing: {long_day(nxt)}, 10:59 PM ET."})
        return {
            "title": "Powerball results",
            "agenda": [(last["date"], "Powerball: the winning numbers and how our picks did", True)],
            "how": "The winning numbers, then our picks for that drawing. Green balls are the "
                   "ones we got right.",
            "blocks": blocks,
        }
    blocks.append({"t": "card", "title": "Our picks for tonight", "when": (when(today, today), "today"),
                   "blocks": [
                       {"t": "draw", "label": "Powerball picks", "numbers": pick["white"], "pick": True,
                        "special": ("Powerball", pick["red"], RED)},
                       {"t": "notes", "label": "Why these numbers",
                        "items": list(zip(pick["white"], luck.pool_notes(draws, today, "white", pick["white"], 69, 5),
                                          [None] * 5)) +
                                 [(pick["red"], luck.pick_notes([luck.coincidence(
                                     draws, today, lambda d: d["red"] == pick["red"], 1 / 26)])[0], RED)]},
                       {"t": "help", "text": HOW_UNPOPULAR.format(high="two numbers") + " " + record},
                       {"t": "label", "text": "What's been coming up"},
                       {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in w["most_lately"]],
                        "help": f"Drawn most in the last 100 drawings. A typical number: about "
                                f"{w['typical_lately']:.0f} times."},
                       {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in w["overdue"]],
                        "help": f"Longest since last drawn. A number usually comes up about every "
                                f"{w['typical_wait']:.0f} drawings."},
                       {"t": "chips", "label": "Red ball, hot lately", "colour": RED,
                        "items": [(n, times(c)) for n, c in red["most_lately"]],
                        "help": f"Last 100 drawings. A typical red ball: about {red['typical_lately']:.0f} times."},
                   ]})
    return {
        "title": "Powerball",
        "when": (f"Drawing tonight · {long_day(today)} · 10:59 PM ET", "today"),
        "agenda": [(today, "Powerball: our picks for tonight's drawing (10:59 PM)", True)],
        "how": "First the last drawing's numbers and how our picks did (green = right). Then our "
               "picks for tonight, with a true coincidence behind each number, and what's been "
               "coming up. The small text under each stat ball is how many times it came up, or "
               "how long since it did.",
        "blocks": blocks,
    }


FLORIDA = {"Fantasy 5": "fantasy5", "Pick 3": "pick3", "Pick 4": "pick4"}


def florida(today, store, dry_run):
    """Every day: last night's evening numbers, how our picks did, and our
    picks for tonight."""
    loaded = dict(zip(FLORIDA, in_parallel([
        lambda g=g: history(store, f"history/{FLORIDA[g]}.json.gz",
                            lambda known: sources.florida_evening(g, known))
        for g in FLORIDA])))
    yesterday = today - dt.timedelta(days=1)
    blocks = []
    spots = ["1st", "2nd", "3rd", "4th"]
    for game, slug in FLORIDA.items():
        draws = [d for d in loaded[game] if d["date"] < today]
        digits = game != "Fantasy 5"
        rng = luck.today_rng(game, today)
        if digits:
            stats = lotto.digit_stats(draws)
            total = luck.date_digits(today.day, len(draws[-1]["numbers"]))
            pick = luck.digits_adding_to(rng, total, len(draws[-1]["numbers"]))
            rec = update_picks(store, f"picks/{slug}.json", draws,
                               lambda p, d: lotto.digit_matches(p, d["numbers"]), pick, today, dry_run)
            expected, unit = len(pick) / 10, "digits"
        else:
            stats = lotto.pool_stats(draws, "numbers", range(1, 37), top=5)
            avoid = draws[-1]["numbers"] + [n for n, _ in stats["most_lately"]]
            pick = luck.unpopular_pick(rng, 36, 5, avoid, high=1)
            rec = update_picks(store, f"picks/{slug}.json", draws,
                               lambda p, d: lotto.pool_matches(p, d["numbers"]), pick, today, dry_run)
            expected, unit = 25 / 36, "numbers"
        last, note = latest_draw(draws, yesterday, today, game)
        numbers = last["numbers"] if digits else sorted(last["numbers"])
        fireball = ("Fireball", last["fireball"], ORANGE) if digits and last.get("fireball") is not None else None
        card = result_card(game, last, note, today, numbers, rec.get("last"), digits=digits, special=fireball)
        tonight = [{"t": "draw", "label": f"Our pick for tonight ({short_day(today)})", "numbers": pick,
                    "digits": digits, "pick": True}]
        if digits:
            adds = (f"{today.day}, today's date" if total == today.day
                    else f"{total} ({today.day}, today's date: {' + '.join(str(today.day))} = {total})")
            tonight += [
                {"t": "notes", "label": "Why these digits", "digits": True,
                 "items": [(None, f"They add up to {adds}", None)] +
                          [(g, note, None) for g, note in zip(pick, luck.digit_notes(draws, today, pick))]},
                {"t": "help", "text": HOW_DIGITS + " " + record_line(rec, expected, unit)},
                {"t": "table", "label": "Each spot, last 100 evening draws",
                 "help": f"Each spot is its own 0-9 draw. A typical digit comes up about "
                         f"{stats['typical_lately']:.0f} times in 100.",
                 "head": ["Spot", "Hot digit", "Overdue digit"],
                 "rows": [[spots[i], f"{p['hot'][0]}  ({times(p['hot'][1])})",
                           f"{p['overdue'][0]}  ({p['overdue'][1]} draws)"] for i, p in enumerate(stats["spots"])]},
            ]
        else:
            tonight += [
                {"t": "notes", "label": "Why these numbers",
                 "items": [(n, note, None) for n, note in
                           zip(pick, luck.pool_notes(draws, today, "numbers", pick, 36, 5))]},
                {"t": "help", "text": HOW_UNPOPULAR.format(high="one number") + " "
                                      + record_line(rec, expected, unit)},
                {"t": "label", "text": "What's been coming up"},
                {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in stats["most_lately"]],
                 "help": f"Last 100 evening draws. A typical number: about {stats['typical_lately']:.0f} times."},
                {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in stats["overdue"]],
                 "help": f"Longest since last drawn. A number usually comes up about every "
                         f"{stats['typical_wait']:.0f} draws."},
            ]
        card["blocks"] += [{"t": "rule"}] + tonight
        blocks.append(card)
    return {
        "title": "Florida evening draws",
        "agenda": [(yesterday, "Florida: Fantasy 5, Pick 3 and Pick 4 numbers, and how our picks did", True),
                   (today, "Florida: our picks for tonight's evening draws", True)],
        "how": "One box per game. On top: last night's winning numbers and our pick for them "
               "(green = right). Below the line: our pick for tonight, with a true coincidence behind "
               "each number, then what's been coming up. "
               "All of it counts evening draws only.",
        "blocks": blocks,
    }


# ------------------------------------------------------------ the email

HOW_UNPOPULAR = ("How we pick: random, then checked to be a pick fewer people play: at least {high} "
                 "above 31 (lots of people play birthdays), no runs like 7-8-9, and almost nothing from "
                 "the last draw or the hot list. It wins just as often as any pick, but a win is less "
                 "likely to be shared. The notes are true coincidences from past draws, for fun.")
HOW_DIGITS = ("How we pick: random digits that add up to today's date. Pick 3 and Pick 4 pay a fixed "
              "prize, so this one is just for fun. The notes are true coincidences from past draws.")

FOOTER = ("Every lottery number has the same chance every draw: we tested hot, cold and overdue "
          "numbers, dates, the moon, the markets and the news on every past draw, and nothing beats "
          "chance. So our picks are random, made to be less popular where that helps, with fun facts "
          "attached, and each one is checked against the real draw. The NFL guesses are simple math from this season's stats and the Vegas "
          "line; they don't know about injuries or weather.")

NFL_DAYS_AHEAD = 2  # football guesses go out two days before the games


def build(today, store, dry_run=False):
    game_day = today + dt.timedelta(days=NFL_DAYS_AHEAD)
    steps = [("Florida", lambda: florida(today, store, dry_run))]
    if today.weekday() in POWERBALL_DAYS or (today - dt.timedelta(days=1)).weekday() in POWERBALL_DAYS:
        steps.append(("Powerball", lambda: powerball(today, store, dry_run)))
    steps.append(("NFL recap", lambda: nfl_recap(today, store, dry_run)))
    # Today's games normally went out two days ago; if they didn't (a failed
    # run, or the first week on this schedule), send them today.
    if not store.get(f"nfl/guesses/{today}.json"):
        steps.append(("NFL today", lambda: nfl_preview(today, today, store, dry_run)))
    steps.append(("NFL ahead", lambda: nfl_preview(game_day, today, store, dry_run)))

    def attempt(step):
        name, run = step
        try:
            return run(), None
        except Exception:
            log.error("%s failed:\n%s", name, traceback.format_exc())
            return None, name

    results = in_parallel([lambda s=s: attempt(s) for s in steps])
    sections = [section for section, _ in results if section]
    problems = [name for _, name in results if name]
    if problems:
        sections.append({"title": "Missing today", "blocks": [{"t": "help", "text": (
            "Couldn't get: " + ", ".join(problems) + ". It should be back tomorrow.")}]})

    # "In today's email": one row per day, oldest first.
    days = {}
    for s in sections:
        for d, line, night in s.get("agenda", []):
            days.setdefault(d, [when(d, today, night), []])[1].append(line)
    overview = [(label, lines, tone(d, today)) for d, (label, lines) in sorted(days.items())]

    subject = f"Your numbers · {short_day(today)}"
    if today.weekday() in POWERBALL_DAYS:
        subject += " · Powerball tonight"
    for s in sections:
        if s.get("games"):
            n = s["games"]
            subject += f" · NFL {s['agenda'][0][0]:%a}: {n} game{'s' if n != 1 else ''}"
    return subject, overview, sections, problems


def render(subject, overview, sections):
    return (layout.render_text(subject, overview, sections, FOOTER),
            layout.render_html(subject, overview, sections, FOOTER))


def recipient_key(address):
    """Stands in for an address in the bucket and the logs, which never hold one."""
    return hashlib.sha256(address.strip().lower().encode()).hexdigest()[:12]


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
            ses.send_email(
                FromEmailAddress=os.environ["SENDER"],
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
    marker = f"sent/{today}.json"
    # Who already has today's email, so a retry only goes to the rest.
    done = [] if event.get("force") else (store.get(marker) or {}).get("done", [])
    expected = {recipient_key(a) for a in os.environ["RECIPIENTS"].split(",") if a.strip()}
    if not dry_run and expected <= set(done):
        log.info("already sent for %s", today)
        return {"sent": False, "reason": "already sent"}
    subject, overview, sections, problems = build(today, store, dry_run)
    text, html_body = render(subject, overview, sections)
    if dry_run:
        return {"subject": subject, "text": text, "problems": problems}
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
    subj, overview, sections, _ = build(day, Store(folder=args.data))
    text, page = render(subj, overview, sections)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        f.write("<!doctype html><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                f"<title>{html.escape(subj)}</title>" + page)
    print(text)
