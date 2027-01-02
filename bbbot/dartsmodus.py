"""Harry 2 Jan 2027: 'Let's start with modus super series'. A LOOK before any test: nothing here is a rule, and nothing about 2026's prices or winners is shown (that year is kept back for the final check).

MODUS: twelve players a week in a studio, three groups, best of 7 legs, the same people playing each other several times a day, nearly every day of the year (from September 2022; the Live League
before it, from 2020). Our Statorium plan doesn't have it and Betfair's files don't name the tournament, so it's picked out like this:
  A MODUS MATCH = a Betfair singles match that isn't in Statorium or under a PDC event on Mastercaller (same two players, a day either side), on a day (6am to 6am) when BOTH played 3 or more matches
  that fit, or one that Mastercaller itself files under MODUS or Live League.

What's shown: how many, who, how the days look, which Betfair markets there are, how good the prices are (how long before the off, how many times the price changed: the free files don't say how much was bet), and whether the prices are about right, 2020-25:
favourites and outsiders at the first and last price, and by whether it's a player's first match of the day or a later one."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import median

from .dartself import matches, name_map, norm
from .dartsmkt import stats

MANY, KEPT_BACK = 3, "2026"
OURS = ("modus", "live league", "super series")
NOT_OURS = ("pdc super series", "women", "super series of")
BANDS = (("under 1.5", 1.0, 1.5), ("1.5 to 2", 1.5, 2.0), ("2 to 3", 2.0, 3.0), ("3 to 5", 3.0, 5.0), ("5 and over", 5.0, 51.0))


def is_modus(name: str) -> bool:
    t = (name or "").lower()
    return any(x in t for x in OURS) and not any(x in t for x in NOT_OURS)


def session(t: str, day: str) -> str:
    """The day it belongs to, 6am to 6am: finals night runs past midnight."""
    try:
        return (datetime.fromisoformat(t).replace(tzinfo=None) - timedelta(hours=6)).date().isoformat()
    except (TypeError, ValueError):
        return day


def elsewhere(db, names: set) -> tuple[set, set]:
    """{(pair, day)} known to be another event, and known to be MODUS, a day either side. Betfair's spelling of the names."""
    rows = []
    for sql in ("SELECT day, home, away, 'statorium' FROM st_match WHERE day >= '2019'", "SELECT day, p1_name, p2_name, tournament FROM mc_match WHERE day >= '2019'"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (sql.split("FROM ")[1].split()[0],)).fetchone():
            rows += [(d, norm(a), norm(b), t) for d, a, b, t in db.execute(sql)]
    back = defaultdict(set)
    for bf, other in name_map(names, {r[1] for r in rows} | {r[2] for r in rows}).items():
        back[other].add(bf)
    other, ours = set(), set()
    for d, a, b, t in rows:
        try:
            when = date.fromisoformat(d)
        except ValueError:
            continue
        for x in back.get(a, ()):
            for y in back.get(b, ()):
                for k in (-1, 0, 1):
                    (ours if is_modus(t) else other).add((frozenset((x, y)), (when + timedelta(days=k)).isoformat()))
    return other, ours


def find(db) -> list[dict]:
    """Every MODUS match, oldest first, each side with how many he'd already played that day and that week."""
    at = {m: (t, e) for m, t, e in db.execute("SELECT market_id, COALESCE(inplay_at, sched), event_id FROM dbf WHERE mtype = 'MATCH_ODDS'")}
    ms = [m | dict(t=at[m["id"]][0] or "", event=at[m["id"]][1]) for m in matches(db)]
    other, ours = elsewhere(db, {p for m in ms for p in m["p"]})
    left = []
    for m in ms:
        m["session"], key = session(m["t"], m["day"]), (frozenset(m["p"]), m["day"])
        m["named"] = key in ours
        if m["named"] or key not in other:
            left.append(m)
    busy = Counter((m["session"], p) for m in left for p in m["p"])
    out = [m for m in left if m["named"] or min(busy[(m["session"], p)] for p in m["p"]) >= MANY]
    out.sort(key=lambda m: m["t"])
    today, met = Counter(), Counter()
    for m in out:
        m["before"] = [today[(m["session"], p)] for p in m["p"]]
        m["met"] = met[(m["session"], frozenset(m["p"]))]
        today.update((m["session"], p) for p in m["p"])
        met[(m["session"], frozenset(m["p"]))] += 1
    return out


def report(db) -> str:
    ms = find(db)
    if not ms:
        return "No MODUS matches found in the Betfair files."
    every = Counter(m["day"][:4] for m in matches(db))
    by, days = defaultdict(list), defaultdict(list)
    for m in ms:
        by[m["day"][:4]].append(m)
        days[m["session"]].append(m)
    out = ["MODUS SUPER SERIES, A FIRST LOOK · Betfair prices, no rules, 2026 counted but not opened", "", "HOW MANY, by year: MODUS matches of all Betfair darts · filed as MODUS by Mastercaller · days · players"]
    for y, v in sorted(by.items()):
        out.append(f"  {y}: {len(v)} of {every[y]} · {sum(m['named'] for m in v)} · {len({m['session'] for m in v})} · {len({p for m in v for p in m['p']})}")
    who = Counter(p for m in ms if m["day"] >= "2025" for p in m["p"])
    out += ["\nIS IT REALLY MODUS? the busiest players since 2025: " + ", ".join(f"{p.title()} {n}" for p, n in who.most_common(15))]
    last = sorted(days)[-4:]
    for d in last:
        v = days[d]
        out.append(f"  {datetime.fromisoformat(d):%a %d %b %Y}: {len(v)} matches, {len({p for m in v for p in m['p']})} players, {v[0]['t'][11:16]} to {v[-1]['t'][11:16]}")
    size = [Counter(p for m in v for p in m["p"]) for v in days.values()]
    out += [f"\nA NORMAL DAY: {median(len(v) for v in days.values()):g} matches, {median(len(c) for c in size):g} players, {median(n for c in size for n in c.values()):g} each · the same two meet again the same day in {sum(m['met'] > 0 for m in ms) / len(ms):.0%} of matches"]
    ev = {m["event"] for m in ms if m["day"] >= "2022-09"}
    kinds = Counter(k for k, e in db.execute("SELECT mtype, event_id FROM dbf WHERE day >= '2022-09'") if e in ev)
    out += ["\nBETFAIR MARKETS ON THEM since September 2022: " + (" · ".join(f"{k.replace('_', ' ').lower()} {n}" for k, n in kinds.most_common(12)) or "none")]
    out.append("\nTHE PRICES, by year: first price this long before the off (middle match) · price changes on a player before the off (middle; NOT how many bets) · matches with a price on both sides")
    for y, v in sorted(by.items()):
        h, n = [x for m in v for x in m["open_h"] if x is not None], [x for m in v for x in m["ticks"]]
        out.append(f"  {y}: {median(h):.1f} hours · {median(n):g} changes · {sum(all(m['pre']) for m in v) / len(v):.0%}" if h else f"  {y}: no prices")
    old = [m for m in ms if m["day"] < KEPT_BACK]

    def row(lab, bets):
        s = stats(bets)
        return f"  {lab}: too few (n{s['n']})" if s["n"] < 100 else f"  {lab}: {s['n']} · won {s['ae']:.2f} times what the price says · ROI {s['roi']:+.1%} · z {s['z']:+.1f}"
    side = lambda key, ok=lambda m, i: True: [(m[key][i], m["won"][i]) for m in old for i in (0, 1) if m[key][i] and ok(m, i)]  # noqa: E731
    for key, lab in (("open", "AT THE FIRST PRICE"), ("pre", "AT THE LAST PRICE BEFORE THE OFF")):
        out += [f"\nIS THE PRICE ABOUT RIGHT? {lab}, to the end of 2025, backing everyone", row("everyone", side(key))]
        out += [row(b, side(key, lambda m, i, lo=lo, hi=hi: lo <= m[key][i] < hi)) for b, lo, hi in BANDS]
        out += [row("first match of his day", side(key, lambda m, i: m["before"][i] == 0)), row("second or third", side(key, lambda m, i: 1 <= m["before"][i] <= 2)), row("fourth or later", side(key, lambda m, i: m["before"][i] >= 3))]
    return "\n".join(out)
