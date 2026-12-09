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
import html
import json
import logging
import os
import traceback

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


def nums(ns, width=2):
    return " ".join(f"{n:0{width}d}" for n in ns)


def counted(pairs, fmt=str):
    return " · ".join(f"{fmt(n)} ({c}×)" for n, c in pairs)


def kickoff(iso):
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(EASTERN)
    return t.strftime("%I:%M %p").lstrip("0")


def short(name):
    """'Patrick Mahomes' -> 'P. Mahomes'."""
    first, _, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest else name


# ------------------------------------------------------------ sections
# Each section returns (title, blocks). A block is one of:
#   ("kv", label, value)      a labelled line
#   ("card", heading, lines)  a boxed group (one NFL game)
#   ("note", text)            small grey text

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
        line = f"{kickoff(game['kickoff'])} ET"
        if game["spread"] is not None and game["total"] is not None:
            spread = float(game["spread"])
            fav, by = (game["home"], -spread) if spread < 0 else (game["away"], spread)
            line += f" · Vegas: {fav} by {by:g}, total {float(game['total']):g}" if by else " · Vegas: even"
        lines = [line]
        if g["qbs"]:
            lines.append("Passing yards: " + " · ".join(
                f"{short(q['player'])} ~{q['guess']} ({q['low']}–{q['high']})" for q in g["qbs"]))
        if g["tds"]:
            lines.append("Touchdown chances: " + " · ".join(
                f"{short(t['player'])} {round(t['chance'] * 100)}%" for t in g["tds"]))
        blocks.append(("card", f"{game['away']} @ {game['home']}", lines))
    store.put(f"nfl/guesses/{today}.json", saved)
    blocks.append(("note", "Passing yards: our guess, then the range it should land in about half "
                           "the time. Touchdown chances: how likely each player is to score at "
                           "least once. Starting QB = whoever started his team's last game."))
    n = len(games)
    return f"NFL today: {n} game{'s' if n != 1 else ''}", blocks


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
    blocks = []
    for r in results:
        g = finals[r["game"]["id"]]
        lines = []
        for q in r["qbs"]:
            if q["actual"] is None:
                lines.append(f"{short(q['player'])}: guessed ~{q['guess']}, didn't start (not counted)")
            else:
                mark = "✓ in range" if q["in_range"] else "✗ outside"
                lines.append(f"{short(q['player'])}: guessed ~{q['guess']} ({q['low']}–{q['high']}), "
                             f"threw {q['actual']} {mark}")
        if r["tds"]:
            lines.append("Touchdowns: " + " · ".join(
                f"{short(t['player'])} {round(t['chance'] * 100)}% {'✓' if t['scored'] else '✗'}"
                for t in r["tds"]))
        heading = f"{g['away']} {g['away_score']}, {g['home']} {g['home_score']}"
        blocks.append(("card", heading, lines))
    t = record["totals"]
    if t.get("qb_n"):
        blocks.append(("kv", "Season so far, passing yards",
                       f"{t['qb_in_range']} of {t['qb_n']} landed in the range "
                       f"({round(100 * t['qb_in_range'] / t['qb_n'])}%; the aim is about half). "
                       f"Off by {round(t['qb_miss'] / t['qb_n'])} yards on average."))
    if t.get("td_picks"):
        blocks.append(("kv", "Season so far, touchdowns",
                       f"{t['td_hits']} of {t['td_picks']} picks scored. "
                       f"The chances added up to {t['td_expected']:.0f}, so the closer "
                       f"those two numbers are, the more the percentages can be trusted."))
    return f"How {yesterday:%A}'s NFL guesses did", blocks


def powerball(today, store):
    draws = history(store, "history/powerball.json.gz", sources.powerball)
    last = draws[-1]
    white = lotto.pool_stats(draws, "white", range(1, 70))
    red = lotto.single_stats(draws, "red", range(1, 27))
    mult = f" · Power Play {last['multiplier']}x" if last.get("multiplier") else ""
    blocks = [
        ("kv", f"Last draw ({day_name(last['date'])})",
         f"{nums(last['white'])} · Powerball {last['red']:02d}{mult}"),
        ("kv", f"Most drawn since Oct 2015 ({white['draws']} draws)", counted(white["most"])),
        ("kv", "Most drawn, last 100 draws", counted(white["most_lately"])),
        ("kv", "Least drawn since Oct 2015", counted(white["least"])),
        ("kv", "Longest wait", " · ".join(
            f"{n} ({w} draws, since {day_name(d)})" for n, w, d in white["longest_wait"][:3])),
        ("kv", "Drawn together most", " · ".join(
            f"{a} & {b} ({c}×)" for (a, b), c in white["pairs"])),
        ("kv", "Red Powerball, most drawn", counted(red["most"])),
        ("kv", "Red Powerball, last 100 draws", counted(red["most_lately"])),
        ("note", f"On average each white ball has come up {white['average']:.0f} times."),
    ]
    title = "Powerball: drawing tonight, 10:59 PM ET"
    return title, blocks


def florida(today, store):
    games = ("Fantasy 5", "Pick 3", "Pick 4")
    files = {"Fantasy 5": "fantasy5", "Pick 3": "pick3", "Pick 4": "pick4"}
    loaded = dict(zip(games, in_parallel([
        lambda g=g: history(store, f"history/{files[g]}.json.gz",
                            lambda known: sources.florida_evening(g, known))
        for g in games])))
    blocks = []
    f5 = loaded["Fantasy 5"]
    s = lotto.pool_stats(f5, "numbers", range(1, 37))
    last = f5[-1]
    blocks += [
        ("card", f"Fantasy 5 · {day_name(last['date'])} evening", [
            f"Numbers: {nums(sorted(last['numbers']))}",
            f"Most drawn since July 2001 ({s['draws']} evening draws): {counted(s['most'])}",
            f"Most drawn, last 100 evenings: {counted(s['most_lately'])}",
            f"Least drawn: {counted(s['least'])}",
            "Longest wait: " + " · ".join(f"{n} ({w} draws)" for n, w, _ in s["longest_wait"][:3]),
            "Drawn together most: " + " · ".join(f"{a} & {b} ({c}×)" for (a, b), c in s["pairs"]),
        ]),
    ]
    for game in ("Pick 3", "Pick 4"):
        draws = loaded[game]
        d = lotto.digit_stats(draws)
        last = draws[-1]
        fb = f" · Fireball {last['fireball']}" if last["fireball"] is not None else ""
        order = ["1st", "2nd", "3rd", "4th"]
        blocks.append(("card", f"{game} · {day_name(last['date'])} evening", [
            f"Numbers: {'-'.join(map(str, last['numbers']))}{fb}",
            "Most common digit by spot, last 100 evenings: " + " · ".join(
                f"{order[i]}: {p['most_lately'][0]} ({p['most_lately'][1]}×)"
                for i, p in enumerate(d["positions"])),
            "Longest wait by spot: " + " · ".join(
                f"{order[i]}: {p['longest_wait'][0]} ({p['longest_wait'][1]} draws)"
                for i, p in enumerate(d["positions"])),
            f"Most repeated, last 2 years (exact order): {counted(d['top_exact'])}",
            f"Most repeated, last 2 years (any order): {counted(d['top_any_order'])}",
        ]))
    return "Florida evening draws", blocks


# ------------------------------------------------------------ the email

FOOTER = ("Every lottery number has the same chance every draw. These show what has happened, "
          "not what will. NFL guesses are simple math from this season's stats and the Vegas line; "
          "they don't know about injuries or weather.")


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
    parts = [section for section, _ in results if section]
    problems = [name for _, name in results if name]
    subject = f"Your numbers · {day_name(today)}"
    for title, _ in parts:
        if title.startswith("NFL today: "):
            subject += f" · NFL: {title.removeprefix('NFL today: ')}"
        elif title.startswith("Powerball"):
            subject += " · Powerball tonight"
    return subject, parts, problems


def render_text(subject, parts, problems):
    out = [subject, ""]
    for title, blocks in parts:
        out += [title.upper(), ""]
        for b in blocks:
            if b[0] == "kv":
                out.append(f"{b[1]}: {b[2]}")
            elif b[0] == "card":
                out.append(b[1])
                out += [f"  {line}" for line in b[2]]
                out.append("")
            else:
                out.append(f"({b[1]})")
        out.append("")
    if problems:
        out.append("Couldn't get today: " + ", ".join(problems))
    out.append(FOOTER)
    return "\n".join(out)


def render_html(subject, parts, problems):
    e = html.escape
    css = {
        "body": "margin:0;padding:0;background:#f4f4f1;",
        "wrap": "max-width:620px;margin:0 auto;padding:16px;font-family:-apple-system,Segoe UI,"
                "Roboto,Helvetica,Arial,sans-serif;color:#1f2328;font-size:16px;line-height:1.45;",
        "h1": "font-size:20px;margin:4px 0 16px;",
        "h2": "font-size:17px;margin:24px 0 8px;padding-bottom:4px;border-bottom:2px solid #2f6f4f;",
        "kv": "margin:6px 0;",
        "label": "color:#5b616b;font-size:14px;display:block;",
        "card": "background:#fff;border:1px solid #dcdcd6;border-radius:8px;padding:10px 12px;margin:8px 0;",
        "card_h": "font-weight:600;margin-bottom:4px;",
        "line": "margin:2px 0;",
        "note": "color:#6b7079;font-size:13px;margin:8px 0;",
    }
    h = [f'<div style="{css["body"]}"><div style="{css["wrap"]}">',
         f'<div style="{css["h1"]}">{e(subject)}</div>']
    for title, blocks in parts:
        h.append(f'<div style="{css["h2"]}">{e(title)}</div>')
        for b in blocks:
            if b[0] == "kv":
                h.append(f'<div style="{css["kv"]}"><span style="{css["label"]}">{e(b[1])}</span>{e(b[2])}</div>')
            elif b[0] == "card":
                h.append(f'<div style="{css["card"]}"><div style="{css["card_h"]}">{e(b[1])}</div>')
                h += [f'<div style="{css["line"]}">{e(line)}</div>' for line in b[2]]
                h.append("</div>")
            else:
                h.append(f'<div style="{css["note"]}">{e(b[1])}</div>')
    if problems:
        h.append(f'<div style="{css["note"]}">Couldn\'t get today: {e(", ".join(problems))}</div>')
    h.append(f'<div style="{css["note"]};margin-top:24px">{e(FOOTER)}</div></div></div>')
    return "\n".join(h)


def send(subject, text, html_body):
    import boto3
    ses = boto3.client("sesv2")
    for to in [a.strip() for a in os.environ["RECIPIENTS"].split(",") if a.strip()]:
        ses.send_email(
            FromEmailAddress=os.environ["SENDER"],
            Destination={"ToAddresses": [to]},  # one at a time: nobody sees the others
            Content={"Simple": {
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {"Text": {"Data": text, "Charset": "UTF-8"},
                         "Html": {"Data": html_body, "Charset": "UTF-8"}},
            }},
        )


def lambda_handler(event, context):
    event = event or {}
    today = dt.date.fromisoformat(event["date"]) if event.get("date") else dt.datetime.now(EASTERN).date()
    dry_run = bool(event.get("dry_run"))
    store = Store(bucket=os.environ["BUCKET"])
    marker = f"sent/{today}.json"
    if not event.get("force") and not dry_run and store.get(marker):
        log.info("already sent for %s", today)
        return {"sent": False, "reason": "already sent"}
    subject, parts, problems = build(today, store, dry_run)
    text, html_body = render_text(subject, parts, problems), render_html(subject, parts, problems)
    if dry_run:
        return {"subject": subject, "text": text, "problems": problems}
    send(subject, text, html_body)
    store.put(marker, {"subject": subject, "problems": problems,
                       "at": dt.datetime.now(dt.timezone.utc).isoformat()})
    log.info("sent %r, problems: %s", subject, problems)
    return {"sent": True, "subject": subject, "problems": problems}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Preview the daily email locally (never sends).")
    parser.add_argument("--date", help="YYYY-MM-DD, default today (Eastern)")
    parser.add_argument("--out", default=".dev-data/preview.html")
    parser.add_argument("--data", default=".dev-data", help="folder standing in for the S3 bucket")
    args = parser.parse_args()
    day = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(EASTERN).date()
    subj, sections, issues = build(day, Store(folder=args.data))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        f.write(f"<!doctype html><meta charset='utf-8'><title>{html.escape(subj)}</title>"
                + render_html(subj, sections, issues))
    print(render_text(subj, sections, issues))
