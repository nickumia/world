"""The 9am email: NFL guesses on game days, how yesterday's guesses did,
Powerball on draw days (Mon/Wed/Sat), and Florida's evening draws every day.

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


# ------------------------------------------------------------ formatting helpers

def day_name(d):
    return f"{d:%a %b} {d.day}"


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
# Each returns a section for layout.py: {"title", "how", "blocks", "overview"}
# ("overview" is its line in the "In today's email" box), or None.

def nfl_today(today, store):
    games = sources.nfl_games(today)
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
        sub = f"{kickoff(game['kickoff'])} ET"
        pts = nfl.implied_points(game)
        if pts:
            spread = float(game["spread"])
            fav, by = (game["home"], -spread) if spread < 0 else (game["away"], spread)
            sub += f" · Vegas favors {fav} by {by:g}" if by else " · Vegas: even game"
            sub += f" · expected score {game['away']} {pts[game['away']]:g}, {game['home']} {pts[game['home']]:g}"
        inner = []
        if g["qbs"]:
            inner.append({"t": "table", "head": ["Quarterback", "Our guess", "Likely range"], "right": {1, 2},
                          "rows": [[f"{q['player']} ({q['team']})", f"{q['guess']} yds",
                                    f"{q['low']}–{q['high']}"] for q in g["qbs"]]})
        if g["tds"]:
            inner.append({"t": "bars", "label": "Most likely to score a touchdown",
                          "items": [(f"{t['player']} ({t['team']})", round(t["chance"] * 100))
                                    for t in g["tds"]]})
        blocks.append({"t": "card", "title": f"{game['away']} at {game['home']}", "sub": sub, "blocks": inner})
    store.put(f"nfl/guesses/{today}.json", saved)
    n = len(games)
    return {
        "title": f"NFL today ({n} game{'s' if n != 1 else ''})",
        "overview": f"NFL: guesses for today's {n} game{'s' if n != 1 else ''}",
        "how": "Our guess is how many passing yards we expect from each starting quarterback "
               "(whoever started his team's last game). The real number should land inside "
               "the likely range about half the time. The touchdown bars show each player's "
               "chance to score at least once: 50% is a coin flip.",
        "blocks": blocks,
    }


def nfl_yesterday(today, store, dry_run):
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
    t = record["totals"]
    tiles = []
    if t.get("qb_n"):
        tiles.append((f"{t['qb_in_range']} of {t['qb_n']}", "QB guesses landed in the range",
                      f"{round(100 * t['qb_in_range'] / t['qb_n'])}%. Goal: about half."))
    if t.get("td_picks"):
        tiles.append((f"{t['td_hits']} of {t['td_picks']}", "touchdown picks scored",
                      f"Our percentages predicted about {t['td_expected']:.0f}."))
    blocks = [{"t": "tiles", "items": tiles}] if tiles else []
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
    return {
        "title": f"How {yesterday:%A}'s NFL guesses did",
        "overview": f"NFL: how {yesterday:%A}'s guesses did",
        "how": "The two boxes are the season so far. If the guesses are any good, about half of "
               "the quarterbacks land in their range, and the number of touchdown picks that "
               "scored comes close to what our percentages predicted. Below: yesterday's "
               "quarterbacks, and which touchdown picks scored.",
        "blocks": blocks,
    }


def powerball(today, store):
    draws = history(store, "history/powerball.json.gz", sources.powerball)
    last = draws[-1]
    w = lotto.pool_stats(draws, "white", range(1, 70))
    red = lotto.single_stats(draws, "red", range(1, 27))
    mult = f"Power Play {last['multiplier']}x" if last.get("multiplier") else None
    blocks = [
        {"t": "card", "title": f"Last draw: {day_name(last['date'])}", "blocks": [
            {"t": "draw", "label": "Winning numbers", "numbers": last["white"],
             "special": ("Powerball", last["red"], RED), "note": mult}]},
        {"t": "card", "title": "White balls", "blocks": [
            {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in w["most_lately"]],
             "help": f"Drawn most in the last 100 draws. A typical number: about {w['typical_lately']:.0f} times."},
            {"t": "chips", "label": "Most drawn since 2015", "items": [(n, times(c)) for n, c in w["most"]],
             "help": f"Out of {w['draws']:,} draws. A typical number: about {w['typical']:.0f} times."},
            {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in w["overdue"]],
             "help": f"Longest since last drawn. A number usually comes up about every "
                     f"{w['typical_wait']:.0f} draws."},
            {"t": "chips", "label": "Often drawn together",
             "items": [(f"{a} & {b}", times(c)) for (a, b), c in w["pairs"]],
             "help": f"Pairs seen in the same draw most often. A typical pair: about {w['typical_pair']:.0f} times."},
        ]},
        {"t": "card", "title": "Red Powerball", "blocks": [
            {"t": "chips", "label": "Hot lately", "colour": RED,
             "items": [(n, times(c)) for n, c in red["most_lately"]],
             "help": f"Last 100 draws. A typical red ball: about {red['typical_lately']:.0f} times."},
        ]},
    ]
    return {
        "title": "Powerball (drawing tonight, 10:59 PM ET)",
        "overview": "Powerball: last draw and what's been coming up (drawing tonight)",
        "how": "Each ball shows a number, and the small text under it shows how many times it came "
               "up (or, for Overdue, how many draws since it last came up). Compare it with the "
               "typical value in grey to see how unusual it is.",
        "blocks": blocks,
    }


def florida(today, store):
    games = ("Fantasy 5", "Pick 3", "Pick 4")
    files = {"Fantasy 5": "fantasy5", "Pick 3": "pick3", "Pick 4": "pick4"}
    loaded = dict(zip(games, in_parallel([
        lambda g=g: history(store, f"history/{files[g]}.json.gz",
                            lambda known: sources.florida_evening(g, known))
        for g in games])))
    f5 = loaded["Fantasy 5"]
    s = lotto.pool_stats(f5, "numbers", range(1, 37))
    blocks = [{"t": "card", "title": f"Fantasy 5 · {day_name(f5[-1]['date'])}", "blocks": [
        {"t": "draw", "label": "Winning numbers", "numbers": sorted(f5[-1]["numbers"])},
        {"t": "chips", "label": "Hot lately", "items": [(n, times(c)) for n, c in s["most_lately"]],
         "help": f"Last 100 evening draws. A typical number: about {s['typical_lately']:.0f} times."},
        {"t": "chips", "label": "Most drawn since 2001", "items": [(n, times(c)) for n, c in s["most"]],
         "help": f"Out of {s['draws']:,} evening draws. A typical number: about {s['typical']:,.0f} times."},
        {"t": "chips", "label": "Overdue", "items": [(n, f"{d} draws") for n, d in s["overdue"]],
         "help": f"Longest since last drawn. A number usually comes up about every {s['typical_wait']:.0f} draws."},
        {"t": "chips", "label": "Often drawn together",
         "items": [(f"{a} & {b}", times(c)) for (a, b), c in s["pairs"]],
         "help": f"A typical pair: about {s['typical_pair']:.0f} times."},
    ]}]
    spots = ["1st", "2nd", "3rd", "4th"]
    for game in ("Pick 3", "Pick 4"):
        draws = loaded[game]
        d = lotto.digit_stats(draws)
        last = draws[-1]
        fireball = ("Fireball", last["fireball"], ORANGE) if last["fireball"] is not None else None
        blocks.append({"t": "card", "title": f"{game} · {day_name(last['date'])}", "blocks": [
            {"t": "draw", "label": "Winning numbers", "numbers": last["numbers"], "digits": True,
             "special": fireball},
            {"t": "table", "label": "Each spot, last 100 evening draws",
             "help": f"Each spot is its own 0-9 draw. A typical digit comes up about "
                     f"{d['typical_lately']:.0f} times in 100 draws.",
             "head": ["Spot", "Hot digit", "Overdue digit"],
             "rows": [[spots[i], f"{p['hot'][0]}  ({times(p['hot'][1])})",
                       f"{p['overdue'][0]}  ({p['overdue'][1]} draws)"] for i, p in enumerate(d["spots"])]},
        ]})
    return {
        "title": "Florida evening draws",
        "overview": "Florida: last night's Fantasy 5, Pick 3 and Pick 4",
        "how": "Last night's evening numbers for each game, then what's been coming up. "
               "All the stats count evening draws only. The grey line under each one says "
               "what a typical value is, so you can see what stands out.",
        "blocks": blocks,
    }


# ------------------------------------------------------------ the email

FOOTER = ("Every lottery number has the same chance every draw. These stats show what has "
          "happened, not what will. The NFL guesses are simple math from this season's stats "
          "and the Vegas line; they don't know about injuries or weather.")


def build(today, store, dry_run=False):
    steps = [("NFL today", lambda: nfl_today(today, store)),
             ("NFL recap", lambda: nfl_yesterday(today, store, dry_run))]
    if today.weekday() in POWERBALL_DAYS:
        steps.append(("Powerball", lambda: powerball(today, store)))
    steps.append(("Florida", lambda: florida(today, store)))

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
    subject = f"Your numbers · {day_name(today)}"
    games = next((s for s in sections if s["title"].startswith("NFL today")), None)
    if games:
        subject += " · " + games["title"].removeprefix("NFL today (").rstrip(")").replace("game", "NFL game")
    if any(s["title"].startswith("Powerball") for s in sections):
        subject += " · Powerball tonight"
    overview = [s["overview"] for s in sections if s.get("overview")]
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
