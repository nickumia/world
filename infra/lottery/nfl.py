"""NFL guesses: each starting QB's passing yards and who is likely to score a
touchdown, from this season's game-by-game stats and the Vegas line.

Deliberately simple, so it is cheap to run and easy to explain. Every guess is
saved and checked against the box score the next morning, so the email can
say how good the guesses actually are.
"""
import math
import re
import statistics

# How hard small samples are pulled toward the league average, in "games".
QB_PRIOR_GAMES = 3
DEFENSE_PRIOR_GAMES = 4
PLAYER_PRIOR_GAMES = 4
QB_SPREAD_PRIOR = 75.0   # typical game-to-game swing in a QB's passing yards
HALF_BAND = 0.67         # +/- this many swings covers about half of outcomes
MIN_QB_ATTEMPTS = 10
# Replaying weeks 5-13 of 2026 (each week guessed from the weeks before it),
# the raw touchdown chances ran about 12% high; this pulls them back in line.
TD_CALIBRATION = 0.85


def norm(name):
    """'A.J. Brown Jr.' and 'AJ Brown' compare equal."""
    name = re.sub(r"[^a-z ]", "", name.lower().replace("-", " "))
    return " ".join(w for w in name.split() if w not in {"jr", "sr", "ii", "iii", "iv", "v"})


def _num(row, field):
    try:
        return float(row.get(field) or 0)
    except ValueError:
        return 0.0


class Season:
    """This season's player-game rows, indexed by team and game."""

    def __init__(self, rows):
        self.rows = rows
        self.games = {}  # (team, game_id) -> team totals for that game
        self.game_rows = {}  # (team, game_id) -> player rows
        self.player_rows = {}  # player_id -> rows, any team
        for r in rows:
            self.game_rows.setdefault((r["team"], r["game_id"]), []).append(r)
            self.player_rows.setdefault(r["player_id"], []).append(r)
            key = (r["team"], r["game_id"])
            g = self.games.setdefault(key, {
                "order": (r["season_type"] != "REG", int(r["week"])),
                "opp": r["opponent_team"], "pass_yds": 0.0, "tds": 0.0, "touches": 0.0,
            })
            g["pass_yds"] += _num(r, "passing_yards")
            g["tds"] += _num(r, "rushing_tds") + _num(r, "receiving_tds")
            g["touches"] += _num(r, "carries") + _num(r, "targets")
        self.by_team = {}
        for (team, gid), g in self.games.items():
            self.by_team.setdefault(team, []).append((g["order"], gid))
        for team in self.by_team:
            self.by_team[team] = [gid for _, gid in sorted(self.by_team[team])]
        self.allowed = {}  # team -> passing yards allowed per game
        for (team, _), g in self.games.items():
            self.allowed.setdefault(g["opp"], []).append(g["pass_yds"])
        totals = [g["pass_yds"] for g in self.games.values()]
        self.league_pass = statistics.mean(totals) if totals else 220.0
        self.league_tds = statistics.mean(g["tds"] for g in self.games.values()) if totals else 2.4
        starters = [self._starter(t, gid) for t, gid in self.games]
        yards = [_num(r, "passing_yards") for r in starters if r]
        self.league_qb = statistics.mean(yards) if yards else 215.0

    def _rows(self, team, gid):
        return self.game_rows.get((team, gid), [])

    def _starter(self, team, gid):
        qbs = [r for r in self._rows(team, gid) if _num(r, "attempts") >= MIN_QB_ATTEMPTS]
        return max(qbs, key=lambda r: _num(r, "attempts")) if qbs else None

    # ------------------------------------------------------------ guesses

    def qb_guess(self, team, opp):
        """The QB who started the team's last game, and his yards guess."""
        games = self.by_team.get(team)
        if not games:
            return None
        starter = self._starter(team, games[-1])
        if not starter:
            return None
        mine = sorted((r for r in self.player_rows[starter["player_id"]]
                       if _num(r, "attempts") >= MIN_QB_ATTEMPTS),
                      key=lambda r: (r["season_type"] != "REG", int(r["week"])))
        ys = [_num(r, "passing_yards") for r in mine]
        n = len(ys)
        base = 0.6 * statistics.mean(ys) + 0.4 * statistics.mean(ys[-3:])
        base = (n * base + QB_PRIOR_GAMES * self.league_qb) / (n + QB_PRIOR_GAMES)
        allowed = self.allowed.get(opp, [])
        factor = statistics.mean(allowed) / self.league_pass if allowed else 1.0
        factor = (len(allowed) * factor + DEFENSE_PRIOR_GAMES) / (len(allowed) + DEFENSE_PRIOR_GAMES)
        swing = statistics.stdev(ys) if n >= 3 else QB_SPREAD_PRIOR
        swing = (n * swing + 4 * QB_SPREAD_PRIOR) / (n + 4)
        guess = base * factor
        return {
            "kind": "qb", "team": team, "player": starter["player_display_name"],
            "guess": round(guess / 5) * 5,
            "low": round((guess - HALF_BAND * swing) / 5) * 5,
            "high": round((guess + HALF_BAND * swing) / 5) * 5,
        }

    def td_guesses(self, team, implied_points):
        """Chance each player in the team's last game scores at least once."""
        games = self.by_team.get(team)
        if not games:
            return []
        team_tds = statistics.mean(self.games[(team, g)]["tds"] for g in games)
        recent = games[-4:]
        recent_touches = sum(self.games[(team, g)]["touches"] for g in recent) or 1.0
        scale = 1.0
        if implied_points:
            usual_points = team_tds * 6.9 + 6.0  # offensive TDs plus field goals
            scale = min(1.4, max(0.7, implied_points / usual_points))
        guesses = []
        for r in self._rows(team, games[-1]):
            if _num(r, "carries") + _num(r, "targets") == 0:
                continue
            pid = r["player_id"]
            mine = self.player_rows[pid]
            played = sum(1 for x in mine if _num(x, "carries") + _num(x, "targets") > 0)
            tds = sum(_num(x, "rushing_tds") + _num(x, "receiving_tds") for x in mine)
            share = sum(_num(x, "carries") + _num(x, "targets") for x in mine
                        if x["team"] == team and x["game_id"] in recent) / recent_touches
            rate = (tds + PLAYER_PRIOR_GAMES * share * team_tds) / (played + PLAYER_PRIOR_GAMES)
            guesses.append({
                "kind": "td", "team": team, "player": r["player_display_name"],
                "chance": round(1 - math.exp(-rate * scale * TD_CALIBRATION), 2),
            })
        return sorted(guesses, key=lambda g: -g["chance"])


def implied_points(game):
    """Points Vegas expects each side to score, from the total and the spread."""
    if game.get("total") is None or game.get("spread") is None:
        return {}
    total, spread = float(game["total"]), float(game["spread"])
    return {game["home"]: (total - spread) / 2, game["away"]: (total + spread) / 2}


def guesses_for(season, game, td_per_game=3):
    pts = implied_points(game)
    out = {"game": game, "qbs": [], "tds": []}
    for team, opp in ((game["away"], game["home"]), (game["home"], game["away"])):
        qb = season.qb_guess(team, opp)
        if qb:
            out["qbs"].append(qb)
        out["tds"] += season.td_guesses(team, pts.get(team))
    out["tds"] = sorted(out["tds"], key=lambda g: -g["chance"])[:td_per_game]
    return out


# ------------------------------------------------------------ next morning

def score(day_guesses, boxes):
    """Compare saved guesses with box scores. boxes: game id -> nfl_box()."""
    results = []
    for g in day_guesses:
        box = boxes.get(g["game"]["id"])
        if not box:
            continue
        passing = {norm(k): v for k, v in box["passing"].items()}
        tds = {norm(k): v for k, v in box["tds"].items()}
        qbs = []
        for q in g["qbs"]:
            line = passing.get(norm(q["player"]))
            # Benched or hurt early (or didn't play): not a fair test of the guess.
            started = line is not None and line["attempts"] >= MIN_QB_ATTEMPTS
            actual = line["yards"] if started else None
            qbs.append({**q, "actual": actual,
                        "in_range": actual is not None and q["low"] <= actual <= q["high"]})
        picks = [{**t, "scored": tds.get(norm(t["player"]), 0) > 0} for t in g["tds"]]
        results.append({"game": g["game"], "qbs": qbs, "tds": picks})
    return results


def add_to_record(record, results):
    rec = record or {"qb_n": 0, "qb_in_range": 0, "qb_miss": 0.0,
                     "td_picks": 0, "td_hits": 0, "td_expected": 0.0}
    for r in results:
        for q in r["qbs"]:
            if q["actual"] is None:
                continue  # didn't start: not counted either way
            rec["qb_n"] += 1
            rec["qb_in_range"] += q["in_range"]
            rec["qb_miss"] += abs(q["actual"] - q["guess"])
        for t in r["tds"]:
            rec["td_picks"] += 1
            rec["td_hits"] += t["scored"]
            rec["td_expected"] += t["chance"]
    return rec
