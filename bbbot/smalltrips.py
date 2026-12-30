"""Harry 30 Dec, after the top 15 (fartrips.py): 'it's the small trainers really, and do class 3/4/5 only.'

SMALL: a GB-based yard with 10 to 99 jumps runners in the calendar year BEFORE. Under 10 there's hardly a yard to speak of.
Class 3, 4 and 5 jumps races in GB only (Irish races have no class). FAR is 110+ miles, about three hours in a horsebox; a trip is one yard, one far meeting, one day.
Every runner at Betfair SP after 2% commission, set against all horses at the same price in the same classes. Jumps season, to the end of 2024; 2025 and 2026 stay shut.

JUDGED, written down before running. SMALL YARDS MEAN IT WHEN THEY TRAVEL if the far runners win more than their prices say on both halves of the tracks, and overall by more than
the give or take, and make a profit at SP on both halves.
Yard by yard is to look at only: with hundreds of small yards a few will always look brilliant. The test for that is whether MORE of them are well above their prices than luck allows.

`--allyards` (Harry, two minutes later and before any result was seen: 'I think do all trainers but class 3/4/5 only'): the same thing, judged the same way, on EVERY yard with an
address on file, whatever its size and wherever it's based. The sizes are then only a split to look at."""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import season
from .backed import halves
from .cardfx import _km
from .courses import _clean
from .factors import code
from .fartrips import yards
from .lastone import FAR, MILE
from .ltoexposed import expected, short

FIRST, LAST, ENOUGH = "2016-01-01", "2025-01-01", 100
FEW, MANY, CLASSES, YARD = 10, 100, (7, 8, 9), 30


def sizes(db) -> dict:
    """{(year, trainer_id): jumps runners the year before} for GB-based yards (most of its runners at GB tracks)."""
    ran = defaultdict(Counter)
    for y, typ, reg, tid, n in db.execute("SELECT substr(ra.date, 1, 4), ra.type, ra.region, ru.trainer_id, COUNT(*) FROM runs ru JOIN races2 ra USING(race_id)"
                                          " WHERE ra.date >= '2015-01-01' AND ra.date < ? AND ru.trainer_id IS NOT NULL GROUP BY 1, 2, 3, 4", (LAST,)):
        if code(str(typ or "")) in ("H", "C", "B"):
            ran[(str(int(y) + 1), tid)][reg == "GB"] += n
    return {k: sum(c.values()) for k, c in ran.items() if c[True] > c[False]}


def load(hist, base, every: bool = False) -> tuple[dict, str]:
    db = hist.db
    geo = {n: (a, b) for n, a, b in db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    who, size = yards(hist, geo), sizes(db)
    yard = dict(((r, h), t) for r, h, t in db.execute("SELECT ru.race_id, ru.horse_id, ru.trainer_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ra.date < ?", (FIRST, LAST)))
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows, small, found = [], 0, 0
    for r, h, c, d, hc, b, w, k in f.execute("SELECT race_id, horse_id, course, date, hcap, bsp, won, cls FROM features WHERE code IN ('H','C') AND date >= ? AND date < ? AND bsp > 1 AND cls IN (7, 8, 9)", (FIRST, LAST)):
        d = str(d)[:10]
        if season.only() and not season.on(d):
            continue
        t = yard.get((r, h))
        n, m, place = size.get((d[:4], t), 0), np.nan, _clean(c)
        if every or n >= FEW:
            small += every or n < MANY
            if t in who and place in geo:
                found += every or n < MANY
                m = _km(who[t][1], geo[place]) / MILE
        rows.append((r, str(c), d, hc == 1, b, w == 1, k, str(t or ""), who[t][0] if t in who else "", n, m))
    f.close()
    names = ("race", "course", "day", "hcap", "bsp", "won", "cls", "tid", "yard", "size", "miles")
    kinds = dict(hcap=bool, won=bool, bsp=float, cls=float, size=float, miles=float)
    return {k: np.array(v, kinds.get(k, object)) for k, v in zip(names, zip(*rows))} if rows else {}, f"  the yard's address is on file for {found / max(small, 1):.0%} of {'all' if every else "small yards'"} {small} runners; the rest are left out"


def report(x: dict, note: str = "", every: bool = False) -> str:
    held = halves(x["course"])
    e = expected(x["bsp"], x["won"], np.ones(len(x["race"]), bool))
    got = np.where(x["won"], (x["bsp"] - 1) * 0.98, -1.0)
    small, far, year = (x["size"] >= FEW) & (x["size"] < MANY), x["miles"] >= FAR, np.array([d[:4] for d in x["day"]])
    trip = np.array([f"{a}|{b}|{c}" for a, b, c in zip(x["day"], x["course"], x["tid"])], object)
    A = far if every else small & far

    def trips(m):
        i = np.unique(trip[m].astype(str), return_inverse=True)[1]
        w = np.bincount(i, x["won"][m])
        return len(w), np.mean(w), np.mean(w > 0), np.mean(1 - np.exp(np.bincount(i, np.log1p(-np.minimum(e[m], 0.99)))))

    def row(lab, m, least=50):
        if m.sum() < least:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        n, avg, some, should = trips(m)
        return (f"  {lab}: {int(m.sum())} runners · ROI {got[m].mean():+.1%} · {int(x['won'][m].sum())} won v {e[m].sum():.0f} at their prices, {a:+.1%} (give or take {g:.0%})"
                f" · {n} trips, {avg:.2f} winners a trip · at least one winner on {some:.0%}, prices said {should:.0%}")
    out = [f"{'ALL YARDS' if every else 'SMALL UK YARDS'} ON LONG TRIPS · {FAR}+ miles, about 3 hours · Class 3, 4 and 5 jumps races, jumps season to the end of 2024, every runner at Betfair SP after commission",
           f"  small = {FEW} to {MANY - 1} jumps runners the year before", note, "\nJUDGED", row("ALL YARDS, FAR" if every else "SMALL YARDS, FAR", A), "   " + row("test tracks", A & ~held), "   " + row("held-back tracks", A & held),
           "\nSET AGAINST (to look at only)", *([row("all yards, under 3 hours", x["miles"] < FAR), row("small yards, far", small & far)] if every else []), row("small yards, under 3 hours", small & (x["miles"] < FAR)), row("bigger yards, far", (x["size"] >= MANY) & far), row("bigger yards, under 3 hours", (x["size"] >= MANY) & (x["miles"] < FAR)),
           f"\n{'ALL' if every else 'SMALL'} YARDS, FAR, CUT UP (to look at only)"]
    out += [row(lab, A & (x["cls"] == k)) for lab, k in (("Class 3", 7), ("Class 4", 8), ("Class 5", 9))]
    out += [row(f"{a} to {b} runners the year before", A & (x["size"] >= a) & (x["size"] <= b)) for a, b in (((0, 9),) if every else ()) + ((10, 29), (30, 59), (60, 99)) + (((100, 199), (200, 9999)) if every else ())]
    size = dict(zip(*np.unique(trip[A].astype(str), return_counts=True))) if A.any() else {}
    sent = np.array([size.get(t, 0) if k else 0 for t, k in zip(trip, A)])
    out += [row(lab, A & (sent >= a) & (sent <= b)) for lab, a, b in (("sent one", 1, 1), ("sent two", 2, 2), ("sent three or more", 3, 99))]
    out += [row("handicaps", A & x["hcap"]), row("not handicaps", A & ~x["hcap"]), row("SP under 5/1", A & (x["bsp"] < 6)), row("SP 5/1 to 20/1", A & (x["bsp"] >= 6) & (x["bsp"] <= 21)), row("SP over 20/1", A & (x["bsp"] > 21)),
            row("110 to 175 miles", A & (x["miles"] < 175)), row("175 miles or more", A & (x["miles"] >= 175))]
    out.append("  by year, winners against prices: " + " · ".join(f"{y} {short(x, e, A & (year == y))[0]:+.0%} (n{int((A & (year == y)).sum())})" for y in sorted(set(year)) if (A & (year == y)).sum() >= 50))
    got_z = []
    for t in sorted(set(x["tid"][A])):
        m = A & (x["tid"] == t)
        if m.sum() >= YARD and e[m].sum() >= 2:
            d, sd = x["won"][m].sum() - e[m].sum(), float(np.sqrt((e[m] * (1 - e[m])).sum()))
            got_z.append((d / sd, t, m))
    got_z.sort(key=lambda q: -q[0])
    out.append(f"\nYARD BY YARD (to look at only): {len(got_z)} yards with {YARD}+ far runners")
    hot = sum(z >= 1.64 for z, *_ in got_z)
    out.append(f"  well above their prices: {hot}, and luck alone would give about {0.06 * len(got_z):.0f}")
    out += [row(str(x["yard"][m][0]), m, YARD) for _z, _t, m in got_z[:12]]
    out.append("\nVERDICT (written down before running)")
    if min(int((A & h).sum()) for h in (held, ~held)) < ENOUGH:
        return "\n".join(out + ["  TOO FEW TO JUDGE"])
    a, g = short(x, e, A)
    ok = a > g and all(short(x, e, A & h)[0] > 0 and got[A & h].mean() > 0 for h in (held, ~held))
    return "\n".join(out + [f"  {'yards' if every else 'small yards'} mean it when they travel: {'YES - next, 2025' if ok else 'NOT SHOWN'}"])


def run(hist, base, every: bool = False) -> str:
    if not all(hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in ("geo", "cards")):
        return "The yards' addresses or the racecards aren't on file here."
    x, note = load(hist, base, every)
    return report(x, note, every) if x else "No runners found."
