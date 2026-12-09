"""Lottery stats: what has come up, how often, and what hasn't lately.

None of this predicts a draw. Every number has the same chance every time;
the email says so once, in its footer.
"""
import collections
import itertools

RECENT = 100  # "lately" = the last 100 draws


def _top(counter, n, reverse=True):
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]) if reverse else (kv[1], kv[0]))[:n]


def pool_stats(draws, key, numbers, top=5):
    """Stats for games that draw several different numbers from one pool
    (Powerball white balls, Fantasy 5). `draws` is oldest first."""
    all_time = collections.Counter(n for d in draws for n in d[key])
    lately = collections.Counter(n for d in draws[-RECENT:] for n in d[key])
    for n in numbers:
        all_time.setdefault(n, 0)
        lately.setdefault(n, 0)
    last_seen = {}
    for i, d in enumerate(draws):
        for n in d[key]:
            last_seen[n] = i
    waits = sorted(((len(draws) - 1 - last_seen.get(n, -1), n) for n in numbers), reverse=True)
    pairs = collections.Counter(p for d in draws for p in itertools.combinations(sorted(d[key]), 2))
    return {
        "draws": len(draws),
        "since": draws[0]["date"],
        "most": _top(all_time, top),
        "least": _top(all_time, top, reverse=False),
        "most_lately": _top(lately, top),
        "longest_wait": [(n, w, draws[last_seen[n]]["date"] if n in last_seen else None) for w, n in waits[:top]],
        "pairs": _top(pairs, 3),
        "average": len(draws) * len(draws[-1][key]) / len(numbers),
    }


def single_stats(draws, key, numbers, top=3):
    """Stats for one number per draw (the red Powerball)."""
    all_time = collections.Counter(d[key] for d in draws)
    lately = collections.Counter(d[key] for d in draws[-RECENT:])
    for n in numbers:
        all_time.setdefault(n, 0)
    return {"most": _top(all_time, top), "least": _top(all_time, top, reverse=False),
            "most_lately": _top(lately, top)}


def digit_stats(draws):
    """Pick 3 / Pick 4: digits by position, plus the most repeated full numbers."""
    width = len(draws[-1]["numbers"])
    positions = []
    for p in range(width):
        lately = collections.Counter(d["numbers"][p] for d in draws[-RECENT:])
        last = {}
        for i, d in enumerate(draws):
            last[d["numbers"][p]] = i
        wait_digit = min(range(10), key=lambda dg: last.get(dg, -1))
        positions.append({
            "most_lately": _top(lately, 1)[0],
            "longest_wait": (wait_digit, len(draws) - 1 - last.get(wait_digit, -1)),
        })
    two_years = [d for d in draws if (draws[-1]["date"] - d["date"]).days <= 730]
    combos = collections.Counter("".join(map(str, d["numbers"])) for d in two_years)
    any_order = collections.Counter("".join(sorted(map(str, d["numbers"]))) for d in two_years)
    return {
        "draws": len(draws),
        "positions": positions,
        "top_exact": _top(combos, 3),
        "top_any_order": _top(any_order, 3),
        "two_year_draws": len(two_years),
    }
