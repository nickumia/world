"""Fit the QB passing-yards model (nfl.QB_MODEL). Run once a year, by hand;
not part of the Lambda.

    python3 fit_qb_model.py            # fit on every start since 2021, print QB_MODEL
    python3 fit_qb_model.py --test     # also replay this season's weeks 5+, each week
                                       # fitted only on data before it

Ridge regression (standardized inputs, alpha 30) on every regular-season
start since FIRST_SEASON: the QB's passing yards from Season.qb_features,
which takes his starts so far this season and the Vegas line (nflverse's
schedule file, which has closing lines for every game). Standard library only.
"""
import argparse
import csv
import io
import statistics

import nfl
import sources

FIRST_SEASON = 2021
ALPHA = 30.0
SCHEDULE = "https://github.com/nflverse/nfldata/raw/master/data/games.csv"


def samples_for(season_year, rows, games):
    """(week, features, actual yards, formula guess) for every start from week 3."""
    out = []
    weeks = sorted({int(r["week"]) for r in rows})
    for w in weeks:
        if w < 3:
            continue
        season = nfl.Season([r for r in rows if int(r["week"]) < w])
        starters = {}
        for r in rows:
            if int(r["week"]) == w and nfl._num(r, "attempts") >= nfl.MIN_QB_ATTEMPTS:
                key = (r["team"], r["game_id"])
                if key not in starters or nfl._num(r, "attempts") > nfl._num(starters[key], "attempts"):
                    starters[key] = r
        for (team, gid), r in starters.items():
            g = games.get(gid)
            if not g or g["total_line"] == "" or g["spread_line"] == "":
                continue
            mine = sorted((x for x in season.player_rows.get(r["player_id"], [])
                           if nfl._num(x, "attempts") >= nfl.MIN_QB_ATTEMPTS), key=lambda x: int(x["week"]))
            if not mine:
                continue
            home = g["home_team"] == team
            # nflverse spread_line is the home team's expected margin.
            spread = float(g["spread_line"]) * (1 if home else -1)
            x = season.qb_features(mine, r["opponent_team"], float(g["total_line"]), spread, home)
            q = season.qb_guess(team, r["opponent_team"])
            formula = q["guess"] if q and nfl.norm(q["player"]) == nfl.norm(r["player_display_name"]) else None
            out.append((w, x, nfl._num(r, "passing_yards"), formula))
    return out


def solve(a, b):
    """Gaussian elimination with partial pivoting: a x = b."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c and m[r][c]:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c], strict=True)]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit(xs, ys):
    """Ridge on standardized inputs; returns raw-unit {"intercept", "weights"}."""
    k = len(xs[0])
    mu = [statistics.mean(x[j] for x in xs) for j in range(k)]
    sd = [statistics.pstdev([x[j] for x in xs]) or 1.0 for j in range(k)]
    z = [[(x[j] - mu[j]) / sd[j] for j in range(k)] for x in xs]
    ybar = statistics.mean(ys)
    a = [[sum(r[i] * r[j] for r in z) + (ALPHA if i == j else 0.0) for j in range(k)] for i in range(k)]
    b = [sum(r[i] * (y - ybar) for r, y in zip(z, ys, strict=True)) for i in range(k)]
    beta = solve(a, b)
    weights = [beta[j] / sd[j] for j in range(k)]
    return {"intercept": ybar - sum(w * m for w, m in zip(weights, mu, strict=True)), "weights": weights}


def predict(model, x):
    return model["intercept"] + sum(w * v for w, v in zip(model["weights"], x, strict=True))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--season", type=int, help="current season (default: newest in the schedule)")
    args = ap.parse_args()
    games = {r["game_id"]: r for r in csv.DictReader(io.StringIO(sources.fetch(SCHEDULE, timeout=60).decode()))}
    last = args.season or max(int(g["season"]) for g in games.values() if g["result"] != "")
    data = {}
    for year in range(FIRST_SEASON, last + 1):
        rows = [r for r in sources.nfl_player_weeks(year) if r["season_type"] == "REG"]
        data[year] = samples_for(year, rows, games)
        print(f"{year}: {len(data[year])} starts")
    if args.test:
        hits = {"formula": [], "model": []}
        for w in sorted({s[0] for s in data[last] if s[0] >= 5}):
            train = [s for y in data for s in data[y] if y < last or s[0] < w]
            model = fit([s[1] for s in train], [s[2] for s in train])
            for s in data[last]:
                if s[0] == w and s[3] is not None:
                    hits["model"].append(abs(predict(model, s[1]) - s[2]))
                    hits["formula"].append(abs(s[3] - s[2]))
        for name, miss in hits.items():
            print(f"{last} weeks 5+, {name:7s}: {len(miss)} starts, median miss {statistics.median(miss):.0f} yds, "
                  f"within ±25: {100 * sum(m <= 25 for m in miss) / len(miss):.1f}%, "
                  f"within ±50: {100 * sum(m <= 50 for m in miss) / len(miss):.1f}%")
    every = [s for y in data for s in data[y]]
    model = fit([s[1] for s in every], [s[2] for s in every])
    print(f"\n# fitted on {len(every)} starts, {FIRST_SEASON}-{last}")
    print("QB_MODEL = {")
    print(f'    "intercept": {model["intercept"]:.3f},')
    print("    # season avg, last-3 avg, starts, avg attempts, opponent allowed, league avg,")
    print("    # team implied points, Vegas total, team spread (+ = favored), home")
    print(f'    "weights": [{", ".join(f"{w:.4f}" for w in model["weights"])}],')
    print("}")


if __name__ == "__main__":
    main()
