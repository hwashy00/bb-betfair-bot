"""Harry 30 Dec (trainer intent): 'test the top 15 trainers, uk. Start with what the roi is on backing every runner which is a 3 hour + trip. I want to see if they get at
least 1 on average when travelling far. Remember to leave a couple years open.'

TOP 15: the GB-based yards with most jumps winners in the calendar year BEFORE, so the list changes each year and nobody is on it with hindsight.
FAR: 110+ miles in a straight line, about three hours in a horsebox (addresses from the racecards, as in lastone.py).
A TRIP: one yard, one far meeting, one day. Every runner it had there, over jumps or in a bumper, at any price, backed at Betfair SP after 2% commission.
Jumps season, 2016-24. 2025 and 2026 stay shut.

Written down before running. THE TOP YARDS PAY WHEN THEY TRAVEL if backing every far runner makes a profit on both halves of the tracks and they win more than all horses at
the same price by more than the give or take. One yard is WORTH A LOOK if, with 100+ far runners, it's above its prices in both 2016-20 and 2021-24 and overall by more than
the give or take: with fifteen-odd yards one could manage that by luck, so it would still have to do it in 2025."""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import season
from .backed import halves
from .cardfx import _km, _town, _txt
from .cards import cards
from .courses import _clean
from .factors import code
from .lastone import FAR, MILE
from .ltoexposed import expected, short

FIRST, LAST, TOP, ENOUGH = "2016-01-01", "2025-01-01", 15, 100


def yards(hist, geo: dict) -> dict:
    """{trainer_id: (name, (lat, lon))}, the name and town most of its racecards give."""
    town, name = defaultdict(Counter), defaultdict(Counter)
    for _rid, _d, rc in cards(hist):
        for rn in rc.get("runners") or []:
            t, k = _town(_txt(rn.get("trainer_location"))), rn.get("trainer_id")
            if k and t in geo:
                town[k][t] += 1
                name[k][_txt(rn.get("trainer")) or k] += 1
    return {k: (name[k].most_common(1)[0][0], geo[c.most_common(1)[0][0]]) for k, c in town.items()}


def top(db) -> dict:
    """{year: the GB yards with most jumps winners the year before}. GB = most of its runners that year were at GB tracks."""
    wins, ran = defaultdict(Counter), defaultdict(Counter)
    for y, typ, reg, tid, n, w in db.execute("SELECT substr(ra.date, 1, 4), ra.type, ra.region, ru.trainer_id, COUNT(*), SUM(ru.pos = 1 AND COALESCE(ru.nf, 0) = 0) FROM runs ru JOIN races2 ra USING(race_id)"
                                             " WHERE ra.date >= '2015-01-01' AND ra.date < ? AND ru.trainer_id IS NOT NULL GROUP BY 1, 2, 3, 4", (LAST,)):
        if code(str(typ or "")) in ("H", "C", "B"):
            wins[y][tid] += w or 0
            ran[y][(tid, reg == "GB")] += n
    return {str(int(y) + 1): [t for t, _n in c.most_common() if ran[y][(t, True)] > ran[y][(t, False)]][:TOP] for y, c in wins.items()}


def load(hist, base) -> tuple[dict, list]:
    db = hist.db
    geo = {n: (a, b) for n, a, b in db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    who, best = yards(hist, geo), top(db)
    lost = sorted({t for y, v in best.items() if FIRST[:4] <= y < LAST[:4] for t in v if t not in who})
    yard = dict(((r, h), t) for r, h, t in db.execute("SELECT ru.race_id, ru.horse_id, ru.trainer_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ra.date < ?", (FIRST, LAST)))
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = []
    for r, h, c, d, hc, b, w in f.execute("SELECT race_id, horse_id, course, date, hcap, bsp, won FROM features WHERE code IN ('H','C','B') AND date >= ? AND date < ? AND bsp > 1", (FIRST, LAST)):
        d = str(d)[:10]
        if season.only() and not season.on(d):
            continue
        t, m = yard.get((r, h)), np.nan
        big = t in best.get(d[:4], ())
        if big and t in who and _clean(c) in geo:
            m = _km(who[t][1], geo[_clean(c)]) / MILE
        rows.append((r, str(c), d, hc == 1, b, w == 1, who[t][0] if big and t in who else "", m))
    f.close()
    names, kinds = ("race", "course", "day", "hcap", "bsp", "won", "yard", "miles"), dict(hcap=bool, won=bool, bsp=float, miles=float)
    return {k: np.array(v, kinds.get(k, object)) for k, v in zip(names, zip(*rows))} if rows else {}, lost


def report(x: dict, lost: list = ()) -> str:
    held = halves(x["course"])
    e = expected(x["bsp"], x["won"], np.ones(len(x["race"]), bool))
    got = np.where(x["won"], (x["bsp"] - 1) * 0.98, -1.0)
    far, close, year = x["miles"] >= FAR, x["miles"] < FAR, np.array([d[:4] for d in x["day"]])
    trip = np.array([f"{a}|{b}|{c}" for a, b, c in zip(x["day"], x["course"], x["yard"])], object)

    def trips(m):
        _u, i = np.unique(trip[m].astype(str), return_inverse=True)
        w, none = np.bincount(i, x["won"][m]), np.exp(np.bincount(i, np.log1p(-np.minimum(e[m], 0.99))))
        return len(w), np.mean(np.bincount(i)), np.mean(w), np.mean(w > 0), np.mean(1 - none)

    def row(lab, m, least=50):
        if m.sum() < least:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        n, sent, avg, some, should = trips(m)
        return (f"  {lab}: {int(m.sum())} runners · ROI {got[m].mean():+.1%} · {int(x['won'][m].sum())} won v {e[m].sum():.0f} at their prices, {a:+.1%} (give or take {g:.0%})"
                f" · {n} trips, {sent:.1f} sent, {avg:.2f} winners a trip · at least one winner on {some:.0%} of trips, prices said {should:.0%}")
    out = [f"THE TOP {TOP} UK YARDS ON LONG TRIPS · {FAR}+ miles, about 3 hours · jumps season 2016-24, every runner at Betfair SP after commission",
           f"  top {TOP} = most jumps winners the year before" + (f" · {len(lost)} yards that made it have no address on file and are left out" if lost else ""),
           "\nEVERY FAR RUNNER", row("ALL OF THEM", far), "   " + row("test tracks", far & ~held), "   " + row("held-back tracks", far & held), row("the same yards, under 3 hours", close),
           "\nTO LOOK AT ONLY", row("20/1 or shorter", far & (x["bsp"] <= 21)), row("handicaps", far & x["hcap"]), row("not handicaps", far & ~x["hcap"]), row(f"{FAR} to 175 miles", far & (x["miles"] < 175)), row("175 miles or more", far & (x["miles"] >= 175))]
    size = dict(zip(*np.unique(trip[far].astype(str), return_counts=True))) if far.any() else {}
    sent = np.array([size.get(t, 0) if k else 0 for t, k in zip(trip, far)])
    out += [row(lab, far & (sent >= a) & (sent <= b)) for lab, a, b in (("sent one", 1, 1), ("sent two", 2, 2), ("sent three", 3, 3), ("sent four or more", 4, 99))]
    out.append("  by year: " + " · ".join(f"{y} {got[far & (year == y)].mean():+.0%} (n{int((far & (year == y)).sum())})" for y in sorted(set(year)) if (far & (year == y)).sum() >= 50))
    out.append("\nYARD BY YARD, far runners only, in the years each was in the top 15")
    names, look = sorted({n for n in x["yard"][far]}, key=lambda n: -int((far & (x["yard"] == n)).sum())), []
    for n in names:
        m = far & (x["yard"] == n)
        out.append(row(n, m))
        a, b = m & (year <= "2020"), m & (year > "2020")
        if m.sum() >= ENOUGH and min(a.sum(), b.sum()) >= 30:
            s, g = short(x, e, m)
            if s > g and short(x, e, a)[0] > 0 and short(x, e, b)[0] > 0:
                look.append(n)
    out.append("\nVERDICT (written down before running)")
    if min(int((far & h).sum()) for h in (held, ~held)) < ENOUGH:
        return "\n".join(out + ["  TOO FEW TO JUDGE"])
    a, g = short(x, e, far)
    pay = all(got[far & h].mean() > 0 for h in (held, ~held)) and a > g
    return "\n".join(out + [f"  the top yards pay when they travel: {'YES' if pay else 'NO'}", f"  at least one winner a trip on average: {'YES' if trips(far)[2] >= 1 else 'NO'} ({trips(far)[2]:.2f})",
                            f"  yards worth a look in 2025: {', '.join(look) or 'none'}"])


def run(hist, base) -> str:
    if not all(hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in ("geo", "cards")):
        return "The yards' addresses or the racecards aren't on file here."
    x, lost = load(hist, base)
    return report(x, lost) if x else "No runners found."
