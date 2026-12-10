"""Lottery stats: what has come up, how often, and what hasn't lately.

None of this predicts a draw. Every number has the same chance every time;
the email says so in its footer. Each stat comes with its "typical" value so
the email can say what normal looks like.
"""
import collections
import itertools

RECENT = 100  # "lately" = the last 100 draws


def _top(counter, n):
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def pool_stats(draws, key, numbers, top=5):
    """Games that draw several different numbers from one pool (Powerball
    white balls, Fantasy 5). `draws` is oldest first."""
    pool, picks = len(numbers), len(draws[-1][key])
    recent = draws[-RECENT:]
    all_time = collections.Counter({n: 0 for n in numbers})
    all_time.update(n for d in draws for n in d[key])
    lately = collections.Counter({n: 0 for n in numbers})
    lately.update(n for d in recent for n in d[key])
    last_seen = {}
    for i, d in enumerate(draws):
        for n in d[key]:
            last_seen[n] = i
    waits = sorted(((len(draws) - 1 - last_seen.get(n, -1), n) for n in numbers), reverse=True)
    pairs = collections.Counter(p for d in draws for p in itertools.combinations(sorted(d[key]), 2))
    return {
        "draws": len(draws),
        "most": _top(all_time, top),
        "typical": len(draws) * picks / pool,
        "most_lately": _top(lately, top),
        "typical_lately": len(recent) * picks / pool,
        "overdue": [(n, w) for w, n in waits[:top]],
        "typical_wait": pool / picks,  # a number comes up about once every this many draws
        "pairs": _top(pairs, 3),
        "typical_pair": len(draws) * picks * (picks - 1) / (pool * (pool - 1)),
    }


def single_stats(draws, key, numbers, top=3):
    """One number per draw (the red Powerball)."""
    recent = draws[-RECENT:]
    lately = collections.Counter({n: 0 for n in numbers})
    lately.update(d[key] for d in recent)
    return {"most_lately": _top(lately, top), "typical_lately": len(recent) / len(numbers)}


def digit_stats(draws):
    """Pick 3 / Pick 4: each spot is its own 0-9 draw."""
    width = len(draws[-1]["numbers"])
    recent = draws[-RECENT:]
    spots = []
    for p in range(width):
        lately = collections.Counter(d["numbers"][p] for d in recent)
        last = {}
        for i, d in enumerate(draws):
            last[d["numbers"][p]] = i
        overdue = min(range(10), key=lambda dg: last.get(dg, -1))
        spots.append({"hot": _top(lately, 1)[0],
                      "overdue": (overdue, len(draws) - 1 - last.get(overdue, -1))})
    return {"spots": spots, "typical_lately": len(recent) / 10}


# ------------------------------------------------------------ picks
# "Our picks" for the next draw, made from the stats above: the hottest
# numbers lately plus the most overdue. No pick has a better chance than any
# other, so every pick is saved and scored against the real draw, and the
# email shows how they do next to what random picks would average.

def pool_pick(stats, picks, hot=3):
    """`hot` of the hottest numbers lately, the rest from the most overdue."""
    chosen = [n for n, _ in stats["most_lately"][:hot]]
    for n, _ in stats["overdue"]:
        if len(chosen) == picks:
            break
        if n not in chosen:
            chosen.append(n)
    return sorted(chosen)


def digit_pick(stats):
    """Pick 3 / Pick 4: the hottest digit in each spot."""
    return [s["hot"][0] for s in stats["spots"]]


def pool_matches(pick, drawn):
    return len(set(pick) & set(drawn))


def digit_matches(pick, drawn):
    """Digits right in their own spot."""
    return sum(p == d for p, d in zip(pick, drawn))


def new_record():
    return {"pending": {}, "draws": 0, "matched": 0, "best": 0}


def score_picks(record, draws, matches):
    """Score saved picks whose draw has happened. `record` is new_record()'s
    shape, with pending {date: {"pick": ..., ...}}; `matches(pick, draw)`.
    Returns the newly scored [(date, pick, draw, matched)], oldest first."""
    by_date = {str(d["date"]): d for d in draws[-30:]}
    scored = []
    for day in sorted(record["pending"]):
        d = by_date.get(day)
        if not d:
            continue
        pick = record["pending"].pop(day)
        m = matches(pick, d)
        record["draws"] += 1
        record["matched"] += m
        record["best"] = max(record["best"], m)
        scored.append((day, pick, d, m))
    return scored
