"""Public data the daily email is built from. No keys, standard library only.

- Powerball: NY Open Data (the same numbers in every state).
- Florida Fantasy 5, Pick 3, Pick 4: the Florida Lottery's history PDFs,
  rebuilt every night around 4am ET.
- NFL schedule, betting lines and box scores: ESPN's public site API.
- NFL player stats by game: nflverse (GitHub releases, refreshed daily).
"""
import base64
import csv
import datetime as dt
import gzip
import io
import json
import re
import ssl
import urllib.request
import zlib

USER_AGENT = "setsunaya-daily-numbers/1.0"

# files.floridalottery.com only offers TLS 1.2 with AES128-GCM-SHA256 (RSA key
# exchange), which Python's default cipher list leaves out. Add just that one
# cipher for that host; certificates are still verified.
_FLORIDA_TLS = ssl.create_default_context()
_FLORIDA_TLS.set_ciphers("DEFAULT:AES128-GCM-SHA256")


def fetch(url, timeout=30, first_bytes=None):
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    if first_bytes:
        headers["Range"] = f"bytes=0-{first_bytes - 1}"
    req = urllib.request.Request(url, headers=headers)
    context = _FLORIDA_TLS if url.startswith("https://files.floridalottery.com/") else None
    with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
        data = resp.read()
    # ESPN gzips whether asked or not, and nflverse serves .csv.gz files.
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


# ---------------------------------------------------------------- Powerball

# Since 7 Oct 2015: 5 white balls from 1-69, red Powerball from 1-26.
POWERBALL_RULES_START = "2015-10-07"
POWERBALL_URL = (
    "https://data.ny.gov/resource/d6yy-54nr.json?$limit=50000&$order=draw_date"
    "&$where=draw_date%3E%3D%27{}%27"
)


def powerball(known=None):
    """Every draw under the current rules, oldest first. With `known` (an
    earlier result), only draws after its last one are downloaded."""
    draws = list(known or [])
    since = str(draws[-1]["date"] + dt.timedelta(days=1)) if draws else POWERBALL_RULES_START
    for row in json.loads(fetch(POWERBALL_URL.format(since))):
        nums = [int(n) for n in row["winning_numbers"].split()]
        draws.append({
            "date": dt.date.fromisoformat(row["draw_date"][:10]),
            "white": sorted(nums[:5]),
            "red": nums[5],
            "multiplier": row.get("multiplier"),
        })
    return draws


# ---------------------------------------------------------------- Florida

FLORIDA_PDF = "https://files.floridalottery.com/exptkt/{}.pdf"
FLORIDA_GAMES = {
    # name: (file, first date of the current rules)
    "Fantasy 5": ("ff", dt.date(2001, 7, 16)),  # 1-36 since then (was 1-26)
    "Pick 3": ("p3", dt.date(1988, 1, 1)),
    "Pick 4": ("p4", dt.date(1991, 1, 1)),
}

# The PDFs list the newest draws first, and their first 64 KB holds the last
# one to three years: plenty to bring a saved history up to date.
FLORIDA_RECENT_BYTES = 64 * 1024

_TOKEN = re.compile(rb"(-?[\d.]+)\s+(-?[\d.]+)\s+T[Dd]|\((.*?)(?<!\\)\)\s*Tj|BT")
_DATE = re.compile(r"\d\d/\d\d/\d\d$")
_DRAW = re.compile(r"(\d\d/\d\d/\d\d)\s+(?:([EM])\s+)?((?:\d+\s*-\s*)+\d+)(?:\s+FB\s+(\d))?")


def _pdf_lines(data):
    """Text lines of the PDF in reading order: page by page, column by column.

    The files are Oracle Reports output: ASCII85 + Flate content streams that
    place plain strings with relative TD moves, so no PDF library is needed.
    Pages are laid out in columns, and a day's two draws can straddle two
    columns, so lines are read down each column, not straight across the page.
    """
    for raw in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
        body = raw.strip()
        if body.endswith(b"~>"):
            body = body[:-2]
        try:
            content = zlib.decompress(base64.a85decode(re.sub(rb"\s", b"", body)))
        except (ValueError, zlib.error):
            continue  # fonts, images
        x = y = 0.0
        tokens = []
        for m in _TOKEN.finditer(content):
            if m.group(0) == b"BT":
                x = y = 0.0
            elif m.group(1) is not None:
                x += float(m.group(1))
                y += float(m.group(2))
            else:
                tokens.append((x, y, m.group(3).decode("latin1")))
        starts = sorted({round(x) for x, _, t in tokens if _DATE.match(t)}) or [0]

        def column(x, starts=starts):
            return max([i for i, s in enumerate(starts) if s <= x + 1] or [0])

        lines = {}
        for x, y, text in tokens:
            lines.setdefault((column(x), -round(y)), []).append((x, text))
        for key in sorted(lines):
            yield " ".join(text for _, text in sorted(lines[key]))


def florida_evening(game, known=None):
    """Evening draws of one Florida game since its current rules, oldest first.

    With `known` (an earlier result), only the start of the PDF is downloaded
    and read, and its draws replace the saved ones from that date on. The
    whole file is read only when there is no saved history or it is too old.
    """
    code, _ = FLORIDA_GAMES[game]
    url = FLORIDA_PDF.format(code)
    if known:
        recent = _evening_draws(game, fetch(url, first_bytes=FLORIDA_RECENT_BYTES))
        # The cut can fall mid-page; drop the oldest date read, which may be partial.
        recent = [d for d in recent if d["date"] > recent[0]["date"]] if recent else []
        if recent and recent[0]["date"] <= known[-1]["date"] + dt.timedelta(days=1):
            return [d for d in known if d["date"] < recent[0]["date"]] + recent
    return _evening_draws(game, fetch(url))


def _evening_draws(game, pdf):
    _, since = FLORIDA_GAMES[game]
    seen, draws = set(), []
    for line in _pdf_lines(pdf):
        for date, when, nums, fireball in _DRAW.findall(line):
            day = dt.datetime.strptime(date, "%m/%d/%y").date()
            # Pick 3/4 rows say E or M. Fantasy 5 rows don't: the evening draw
            # is listed first for each date (checked against published results),
            # and before 20 Mar 2023 the evening draw was the only one.
            if when == "M" or day in seen or day < since:
                continue
            seen.add(day)
            draws.append({
                "date": day,
                "numbers": [int(n) for n in re.findall(r"\d+", nums)],
                "fireball": int(fireball) if fireball else None,
            })
    draws.sort(key=lambda d: d["date"])
    return draws


# ---------------------------------------------------------------- NFL

ESPN = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"
NFLVERSE_WEEK = (
    "https://github.com/nflverse/nflverse-data/releases/download/stats_player/"
    "stats_player_week_{}.csv.gz"
)
# ESPN and nflverse disagree on two team codes; nflverse's are used throughout.
TEAM_CODES = {"LAR": "LA", "WSH": "WAS"}


def nfl_games(day):
    """Games on an Eastern-time date (ESPN's `dates=` is Eastern)."""
    board = json.loads(fetch(f"{ESPN}/scoreboard?dates={day:%Y%m%d}"))
    games = []
    for event in board.get("events", []):
        comp = event["competitions"][0]
        teams, score = {}, {}
        for side in comp["competitors"]:
            code = side["team"]["abbreviation"]
            teams[side["homeAway"]] = TEAM_CODES.get(code, code)
            score[side["homeAway"]] = side.get("score")
        odds = (comp.get("odds") or [{}])[0]
        games.append({
            "id": event["id"],
            "kickoff": event["date"],
            "home": teams["home"],
            "away": teams["away"],
            "home_score": score.get("home"),
            "away_score": score.get("away"),
            "status": event["status"]["type"]["name"],
            # spread is the home team's line: -3.5 means home favored by 3.5
            "total": odds.get("overUnder"),
            "spread": odds.get("spread"),
            "season": event["season"]["year"],
            # ESPN numbers playoff weeks 1-5; nflverse numbers them 19-22.
            "postseason": event["season"]["type"] == 3,
            "week": event.get("week", {}).get("number"),
        })
    return games


def nfl_closing_line(event_id):
    """(total, home spread) from the game's own page. The scoreboard drops the
    odds once a game is over; this still has the closing line."""
    summary = json.loads(fetch(f"{ESPN}/summary?event={event_id}"))
    for p in summary.get("pickcenter") or []:
        if p.get("overUnder") is not None:
            return p.get("overUnder"), p.get("spread")
    return None, None


def nfl_week_scores(season, week, postseason=False):
    """Final scores for one week, for the game-total model:
    [{"home", "away", "home_score", "away_score"}], finished games only."""
    kind = 3 if postseason else 2
    board = json.loads(fetch(f"{ESPN}/scoreboard?seasontype={kind}&week={week}&dates={season}"))
    games = []
    for event in board.get("events", []):
        comp = event["competitions"][0]
        if event["status"]["type"]["name"] != "STATUS_FINAL":
            continue
        side = {}
        for s in comp["competitors"]:
            code = s["team"]["abbreviation"]
            side[s["homeAway"]] = (TEAM_CODES.get(code, code), int(s["score"]))
        games.append({"home": side["home"][0], "away": side["away"][0],
                      "home_score": side["home"][1], "away_score": side["away"][1]})
    return games


def nfl_box(event_id):
    """Passing yards and touchdowns, and rushing + receiving touchdowns, per player."""
    summary = json.loads(fetch(f"{ESPN}/summary?event={event_id}"))
    passing, tds = {}, {}
    for team in summary.get("boxscore", {}).get("players", []):
        for cat in team["statistics"]:
            labels = cat.get("labels", [])
            for athlete in cat.get("athletes", []):
                name, stats = athlete["athlete"]["displayName"], athlete["stats"]
                if cat["name"] == "passing" and "YDS" in labels and "C/ATT" in labels:
                    attempts = int(stats[labels.index("C/ATT")].split("/")[1])
                    passing[name] = {"yards": int(stats[labels.index("YDS")]), "attempts": attempts,
                                     "tds": int(stats[labels.index("TD")]) if "TD" in labels else 0}
                if cat["name"] in ("rushing", "receiving") and "TD" in labels:
                    tds[name] = tds.get(name, 0) + int(stats[labels.index("TD")])
    return {"passing": passing, "tds": tds}


# The file has 100+ columns; the guesses use these.
NFL_COLUMNS = ("player_id", "player_display_name", "season_type", "week", "game_id", "team",
               "opponent_team", "attempts", "passing_yards", "passing_tds", "carries", "rushing_tds",
               "targets", "receiving_tds")


def nfl_player_weeks(season):
    """One row per player per game, regular season and playoffs."""
    text = fetch(NFLVERSE_WEEK.format(season), timeout=60).decode("utf-8")
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    keep = [(name, header.index(name)) for name in NFL_COLUMNS]
    return [{name: row[i] for name, i in keep} for row in reader]
