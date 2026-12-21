"""Our picks: random, with a little logic and a little fun.

No pick has better odds than any other (tested on every past draw: hot,
cold, overdue, anniversaries, the date, the moon, the markets, the news and
millions of formulas all land on chance). So the picks are random, and:

- Logic (Powerball, Fantasy 5): the pick avoids what lots of people play
  (birthdays 1-31, runs like 7-8-9, last draw's numbers, the "hot" list).
  It wins just as often, but a win is less likely to be split.
- Fun (every game): the pick is seeded by the date, so it's "today's
  numbers", Pick 3/4 digits add up to today's date, and each number comes
  with a true coincidence from past draws.
"""
import collections
import datetime as dt
import itertools
import random


def today_rng(game, today):
    """The same pick for the same game and day, however often it's built."""
    return random.Random(f"{game}:{today}")


# ------------------------------------------------------------ the moon

SYNODIC = 29.530588853
NEW_MOON = dt.datetime(2000, 1, 6, 18, 14)


def moon_phase(d):
    """0 = new moon, 0.5 = full moon, at 11pm on day d."""
    days = (dt.datetime(d.year, d.month, d.day, 23) - NEW_MOON).total_seconds() / 86400
    return (days / SYNODIC) % 1


def is_full_moon(d):
    return abs(moon_phase(d) - 0.5) < 0.5 / SYNODIC


def last_full_moon(before):
    d = before - dt.timedelta(days=1)
    while not is_full_moon(d):
        d -= dt.timedelta(days=1)
    return d


# ------------------------------------------------------------ picks

def unpopular_pick(rng, size, picks, avoid, high=2):
    """`picks` different numbers from 1..size that people play less: at
    least `high` above 31 (birthdays stop at 31), no three in a row, not all
    from the same ten, and at most one from `avoid` (last draw, hot list)."""
    pool = range(1, size + 1)
    for _ in range(2000):
        p = sorted(rng.sample(pool, picks))
        if sum(n > 31 for n in p) < high:
            continue
        if any(b - a == 1 and c - b == 1 for a, b, c in zip(p, p[1:], p[2:], strict=False)):
            continue
        if len({n // 10 for n in p}) == 1:
            continue
        if len(set(p) & set(avoid)) > 1:
            continue
        return p
    return sorted(rng.sample(pool, picks))


def date_digits(day, width):
    """The sum Pick 3/4 digits aim for: the day of the month, or, past what
    the digits can add up to (27 for Pick 3), the day's digits added."""
    return day if day <= 9 * width else sum(map(int, str(day)))


def date_sum_note(draws, today, total, game):
    """Why digits adding up to the date: how often the winning digits have
    done exactly that (true, counted from the game's history)."""
    width = len(draws[-1]["numbers"])
    hits = [d for d in draws if sum(d["numbers"]) == date_digits(d["date"].day, width)]
    same_day = sum(d["date"].day == today.day for d in hits)
    if total == today.day:
        adds = f"{today.day}, today's date"
    else:
        adds = f"{total}, from today's date ({' + '.join(str(today.day))} = {total})"
    if not hits:
        return f"They add up to {adds}"
    on_day = f"{same_day} of them on a {today.day}{suffix(today.day)}" if same_day != 1 else \
        f"once on a {today.day}{suffix(today.day)}"
    return (f"They add up to {adds}. {game}'s winning digits have done the same {len(hits):,} times "
            f"since {draws[0]['date'].year} (about once every {round(len(draws) / len(hits))} draws), "
            f"{on_day}")


def digits_adding_to(rng, total, width):
    combos = [c for c in itertools.product(range(10), repeat=width) if sum(c) == total]
    return list(rng.choice(combos))


# ------------------------------------------------------------ coincidences

def _since(d):
    return f"{d:%b} {d.day}, {d.year}"


def coincidence(draws, today, hit, p, rest="come up", last_in="came up", where=""):
    """The most striking true fact about one number (or one digit in one
    spot). `hit(draw)` says whether it was in that draw; `p` is its chance
    per draw. Returns [(score, kind, text)], best first."""
    facts = []
    same_date = [d for d in draws if (d["date"].month, d["date"].day) == (today.month, today.day)]
    c = sum(hit(d) for d in same_date)
    if c >= 2:
        ratio = c / max(len(same_date) * p, 1e-9)
        facts.append((1 + ratio, "date",
                      f"Came up{where} on {today:%b} {today.day} in {c} of the last {len(same_date)} years"))
    year_ago = today.replace(year=today.year - 1) if not (today.month == 2 and today.day == 29) else None
    last_year = next((d for d in reversed(same_date) if d["date"] == year_ago), None)
    if last_year and hit(last_year):
        facts.append((3.0, "year", f"Also came up{where} on this date last year ({_since(year_ago)})"))
    moon = last_full_moon(today)
    moon_draw = next((d for d in reversed(draws[-40:]) if d["date"] == moon), None)
    if moon_draw and hit(moon_draw):
        tonight = ". Tonight's another one" if is_full_moon(today) else ""
        facts.append((2.8, "moon", f"Came up{where} on the last full moon ({moon:%b} {moon.day}){tonight}"))
    weekday = [d for d in draws if d["date"].weekday() == today.weekday()][-52:]
    c = sum(hit(d) for d in weekday)
    expected = len(weekday) * p
    if weekday and c >= expected + 2:
        facts.append((1 + c / expected, "weekday",
                      f"Came up{where} {c} times in the last {len(weekday)} {today:%A}s (usually about {expected:.0f})"))
    recent = draws[-100:]
    c = sum(hit(d) for d in recent)
    expected = len(recent) * p
    if c >= expected + 2:
        facts.append((c / expected, "hot", f"Drawn{where} {c} times in the last 100 draws (usually about {expected:.0f})"))
    wait = next((i for i, d in enumerate(reversed(draws)) if hit(d)), len(draws))
    if wait >= 2 / p:
        facts.append((wait * p / 2, "wait", f"Hasn't {rest} in {wait} draws"))
    if not facts:
        last = next((d for d in reversed(draws) if hit(d)), None)
        facts.append((0.1, "last", f"Last {last_in} on {_since(last['date'])}" if last
                      else "Hasn't come up yet"))
    return sorted(facts, key=lambda f: -f[0])


def pick_notes(options, date_match=None):
    """One note per number, preferring a different kind of coincidence for
    each so the notes don't all say the same thing. `options` is a list of
    coincidence() results; `date_match` maps index -> a forced note."""
    used = collections.Counter()
    notes = []
    for i, facts in enumerate(options):
        if date_match and i in date_match:
            notes.append(date_match[i])
            used["match"] += 1
            continue
        score, kind, text = max(facts, key=lambda f: f[0] * (0.5 ** used[f[1]]))
        used[kind] += 1
        notes.append(text)
    return notes


def pool_notes(draws, today, key, numbers, size, picks):
    p = picks / size
    options = [coincidence(draws, today, lambda d, n=n: n in d[key], p) for n in numbers]
    match = {}
    for i, n in enumerate(numbers):
        if n == today.day:
            match[i] = f"Today's date: the {today.day}{suffix(today.day)}"
        elif n == today.month:
            match[i] = f"This month's number ({today:%B} is month {today.month})"
    return pick_notes(options, match)


def digit_notes(draws, today, digits):
    spots = ["1st", "2nd", "3rd", "4th"]
    options = [coincidence(draws, today, lambda d, s=s, g=g: d["numbers"][s] == g, 0.1,
                           rest=f"been the {spots[s]} digit", last_in=f"in the {spots[s]} spot",
                           where=f" as the {spots[s]} digit")
               for s, g in enumerate(digits)]
    return pick_notes(options)


def suffix(n):
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
