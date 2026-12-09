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
