"""NFL predictions: each game's total score (over or under the Vegas line),
each starting QB's passing yards and touchdowns, and who is likely to score a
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
QB_RANGE = 25            # yards either side of the guess; catches about 1 in 4 (2026 wks 5-14: 27%)
MIN_QB_ATTEMPTS = 10
# Replaying weeks 5-13 of 2026 (each week guessed from the weeks before it),
# the raw touchdown chances ran about 12% high; this pulls them back in line.
TD_CALIBRATION = 0.85
TOTAL_PRIOR_GAMES = 3    # game totals: same pull toward the league as the QB guess
HOME_FIELD = 1.0         # points
LEAN_MIN = 1.5           # lean over/under only when we differ from Vegas by this much

# QB passing yards model: a weighted sum of the inputs in Season.qb_features,
# fitted by fit_qb_model.py (ridge regression on every regular-season start
# since 2021). Used whenever the game has a Vegas line; otherwise the formula
# in qb_guess. Refit once a year: python3 fit_qb_model.py
# Fitted Dec 15, 2026 on 2,602 starts (2021-2026 week 14). Replayed on 2026
# weeks 5-14, each week fitted only on data before it: median miss 44 yards
# (formula: 49), within ±25 28.5% (27.3%), within ±50 56% (51%).
QB_MODEL = {
    "intercept": 39.278,
    # season avg, last-3 avg, starts, avg attempts, opponent allowed, league avg,
    # team implied points, Vegas total, team spread (+ = favored), home
    "weights": [0.1201, 0.0417, -0.5735, 0.7442, 0.1834, -0.2409, 2.3634, 2.1149, 0.7070, 2.3549],
}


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
                "opp": r["opponent_team"], "pass_yds": 0.0, "pass_tds": 0.0, "tds": 0.0, "touches": 0.0,
            })
            g["pass_yds"] += _num(r, "passing_yards")
            g["pass_tds"] += _num(r, "passing_tds")
            g["tds"] += _num(r, "rushing_tds") + _num(r, "receiving_tds")
            g["touches"] += _num(r, "carries") + _num(r, "targets")
        self.by_team = {}
        for (team, gid), g in self.games.items():
            self.by_team.setdefault(team, []).append((g["order"], gid))
        for team in self.by_team:
            self.by_team[team] = [gid for _, gid in sorted(self.by_team[team])]
        self.allowed = {}  # team -> passing yards allowed per game
        self.allowed_tds = {}  # team -> passing touchdowns allowed per game
        for g in self.games.values():
            self.allowed.setdefault(g["opp"], []).append(g["pass_yds"])
            self.allowed_tds.setdefault(g["opp"], []).append(g["pass_tds"])
        totals = [g["pass_yds"] for g in self.games.values()]
        self.league_pass = statistics.mean(totals) if totals else 220.0
        self.league_tds = statistics.mean(g["tds"] for g in self.games.values()) if totals else 2.4
        self.league_pass_tds = statistics.mean(g["pass_tds"] for g in self.games.values()) if totals else 1.4
        starters = [self._starter(t, gid) for t, gid in self.games]
        yards = [_num(r, "passing_yards") for r in starters if r]
        self.league_qb = statistics.mean(yards) if yards else 215.0
        qb_tds = [_num(r, "passing_tds") for r in starters if r]
        self.league_qb_tds = statistics.mean(qb_tds) if qb_tds else 1.4

    def _rows(self, team, gid):
        return self.game_rows.get((team, gid), [])

    def _starter(self, team, gid):
        qbs = [r for r in self._rows(team, gid) if _num(r, "attempts") >= MIN_QB_ATTEMPTS]
        return max(qbs, key=lambda r: _num(r, "attempts")) if qbs else None

    # ------------------------------------------------------------ guesses

    def qb_features(self, mine, opp, total, team_spread, home):
        """The model's inputs, from the QB's starts so far (oldest first) and
        the Vegas line. team_spread: + when this team is favored."""
        ys = [_num(r, "passing_yards") for r in mine]
        att = [_num(r, "attempts") for r in mine]
        allowed = self.allowed.get(opp)
        return [statistics.mean(ys), statistics.mean(ys[-3:]), len(ys), statistics.mean(att),
                statistics.mean(allowed) if allowed else self.league_pass, self.league_pass,
                (total + team_spread) / 2, total, team_spread, float(home)]

    def qb_guess(self, team, opp, lines=None):
        """The QB who started the team's last game, and his yards guess.
        lines: (total, team_spread, home) from Vegas, for the model."""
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
        guess = round(base * factor / 5) * 5
        if lines and QB_MODEL:
            x = self.qb_features(mine, opp, *lines)
            guess = round((QB_MODEL["intercept"] + sum(w * v for w, v in zip(QB_MODEL["weights"], x, strict=True))) / 5) * 5
        # Passing touchdowns: same blend and pull, times how many the opponent allows.
        tds = [_num(r, "passing_tds") for r in mine]
        td_base = 0.6 * statistics.mean(tds) + 0.4 * statistics.mean(tds[-3:])
        td_base = (n * td_base + QB_PRIOR_GAMES * self.league_qb_tds) / (n + QB_PRIOR_GAMES)
        allowed_tds = self.allowed_tds.get(opp, [])
        td_factor = (statistics.mean(allowed_tds) / self.league_pass_tds
                     if allowed_tds and self.league_pass_tds else 1.0)
        td_factor = (len(allowed_tds) * td_factor + DEFENSE_PRIOR_GAMES) / (len(allowed_tds) + DEFENSE_PRIOR_GAMES)
        td_rate = td_base * td_factor
        return {
            "kind": "qb", "team": team, "player": starter["player_display_name"],
            "guess": guess,
            "low": guess - QB_RANGE,
            "high": guess + QB_RANGE,
            "tds": round(td_rate, 1),
            # chance of 2+ touchdown passes (Poisson with that average)
            "two_plus": round(1 - math.exp(-td_rate) * (1 + td_rate), 2),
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


def predict_total(scores, game):
    """Our total for `game` from earlier final scores ([{"home", "away",
    "home_score", "away_score"}], oldest first): each side's points =
    league average x its offense x the other side's defense (each 60%
    season / 40% last 3 games, pulled toward the league by 3 games), plus
    home field. Leans over/under only when we differ from Vegas by LEAN_MIN."""
    scored, allowed = {}, {}
    for g in scores:
        for team, _opp, pts, opp_pts in ((g["home"], g["away"], g["home_score"], g["away_score"]),
                                        (g["away"], g["home"], g["away_score"], g["home_score"])):
            scored.setdefault(team, []).append(pts)
            allowed.setdefault(team, []).append(opp_pts)
    every = [p for ps in scored.values() for p in ps]
    if not every:
        return None
    league = statistics.mean(every)

    def rate(xs):
        if not xs:
            return league
        r = 0.6 * statistics.mean(xs) + 0.4 * statistics.mean(xs[-3:])
        return (len(xs) * r + TOTAL_PRIOR_GAMES * league) / (len(xs) + TOTAL_PRIOR_GAMES)

    home, away = game["home"], game["away"]
    home_pts = rate(scored.get(home)) * rate(allowed.get(away)) / league + HOME_FIELD
    away_pts = rate(scored.get(away)) * rate(allowed.get(home)) / league
    total = home_pts + away_pts
    line = float(game["total"]) if game.get("total") is not None else None
    edge = total - line if line is not None else None
    lean = None if edge is None or abs(edge) < LEAN_MIN else ("over" if edge > 0 else "under")
    return {"home_pts": round(home_pts, 1), "away_pts": round(away_pts, 1), "total": round(total, 1),
            "line": line, "edge": round(edge, 1) if edge is not None else None, "lean": lean}


def score_total(pred, home_score, away_score):
    """'hit', 'miss', 'push' or None (no lean / no line)."""
    actual = home_score + away_score
    if not pred or pred.get("lean") is None or pred.get("line") is None:
        return None
    if actual == pred["line"]:
        return "push"
    return "hit" if (actual > pred["line"]) == (pred["lean"] == "over") else "miss"


def team_lines(game, team):
    """(total, team_spread, home) for the QB model, or None without a line.
    ESPN's spread is the home line: -3.5 means the home team is favored."""
    if game.get("total") is None or game.get("spread") is None:
        return None
    home = team == game["home"]
    spread = float(game["spread"])
    return float(game["total"]), -spread if home else spread, home


def guesses_for(season, game, td_per_game=3, scores=None):
    pts = implied_points(game)
    out = {"game": game, "qbs": [], "tds": [],
           "total": predict_total(scores, game) if scores is not None else None}
    for team, opp in ((game["away"], game["home"]), (game["home"], game["away"])):
        qb = season.qb_guess(team, opp, team_lines(game, team))
        if qb:
            out["qbs"].append(qb)
        out["tds"] += season.td_guesses(team, pts.get(team))
    out["tds"] = sorted(out["tds"], key=lambda g: -g["chance"])[:td_per_game]
    return out


# ------------------------------------------------------------ next morning

def score(day_guesses, boxes, finals=None):
    """Compare saved guesses with box scores. boxes: game id -> nfl_box();
    finals: game id -> the final game (for the total)."""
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
                        "actual_tds": line.get("tds") if started else None,
                        "in_range": actual is not None and q["low"] <= actual <= q["high"]})
        picks = [{**t, "scored": tds.get(norm(t["player"]), 0) > 0} for t in g["tds"]]
        game = g["game"]
        final = finals.get(game["id"]) if finals else None
        total = None
        if g.get("total") and final and final.get("home_score") is not None:
            hs, as_ = int(final["home_score"]), int(final["away_score"])
            total = {**g["total"], "actual": hs + as_, "result": score_total(g["total"], hs, as_)}
        results.append({"game": game, "qbs": qbs, "tds": picks, "total": total})
    return results


RECORD_FIELDS = {"qb_n": 0, "qb_in_range": 0, "qb_miss": 0.0, "td_picks": 0, "td_hits": 0,
                 "td_expected": 0.0, "qb_td_n": 0, "qb_td_pred": 0.0, "qb_td_actual": 0,
                 "qb_two_expected": 0.0, "qb_two_hits": 0, "ou_n": 0, "ou_hits": 0,
                 "total_n": 0, "total_miss": 0.0}


def add_to_record(record, results):
    rec = {**RECORD_FIELDS, **(record or {})}  # older records lack the newer fields
    for r in results:
        t = r.get("total")
        if t:
            rec["total_n"] += 1
            rec["total_miss"] += abs(t["actual"] - t["total"])
            if t["result"] in ("hit", "miss"):  # pushes and no-lean games don't count
                rec["ou_n"] += 1
                rec["ou_hits"] += t["result"] == "hit"
        for q in r["qbs"]:
            if q["actual"] is None:
                continue  # didn't start: not counted either way
            rec["qb_n"] += 1
            rec["qb_in_range"] += q["in_range"]
            rec["qb_miss"] += abs(q["actual"] - q["guess"])
            if q.get("tds") is not None and q.get("actual_tds") is not None:
                rec["qb_td_n"] += 1
                rec["qb_td_pred"] += q["tds"]
                rec["qb_td_actual"] += q["actual_tds"]
                rec["qb_two_expected"] += q["two_plus"]
                rec["qb_two_hits"] += q["actual_tds"] >= 2
        for t in r["tds"]:
            rec["td_picks"] += 1
            rec["td_hits"] += t["scored"]
            rec["td_expected"] += t["chance"]
    return rec
