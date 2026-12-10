"""Collateral form in the better races: has a horse BEATEN a rival (in similar conditions to today's race)
that has SINCE WON at today's level or higher? Everything uses only results dated before today's race.

Level: Grade 1 < Grade 2 < Grade 3 < Listed < Class 1 (ungraded) < Class 2 < Class 3 < Class 4 ...
(lower = better). Irish races only have a level when the index knows their grade.
Similar conditions: same race code (hurdle / chase / bumper / flat), same going side (soft side vs good side),
trip within 4f over jumps or 2f on the Flat.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from datetime import date as _date

from .steamers import PERIODS, _band, _num

GRADE_LEVEL = {"Grade 1": 1, "Grade 2": 2, "Grade 3": 3, "Listed": 4}


def level(cls, grade, region) -> int | None:
    if grade in GRADE_LEVEL:
        return GRADE_LEVEL[grade]
    if region == "IRE":
        return None
    m = re.search(r"(\d)", str(cls or ""))
    return 4 + int(m.group(1)) if m else None


def going_side(g) -> str:
    g = str(g or "").lower()
    if "standard" in g or "slow" in g or "fast" in g:
        return "aw"
    return "soft" if ("soft" in g or "heavy" in g or "yield" in g) else "good"


def collect(hist, codes: str = "HCB", recent: int = 4, max_days: int = 730) -> list[tuple]:
    """(period, level, hcap, lines similar, lines any, p10, bsp, won) per runner in a GB Class 1-3 / Irish graded
    race from 2016 that has Betfair prices."""
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10, a10, bsp, won in db.execute(
            "SELECT day, venue, name, p10, a10, bsp, won FROM bfhist"):
        p10, bsp = _num(p10), _num(bsp)
        if bsp and bsp > 1:
            ok10 = p10 if p10 and p10 > 1 and _num(a10) is not None and a10 <= 10 else None
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (ok10, bsp, int(won or 0))
    have = {r[1] for r in db.execute("PRAGMA table_info(races2)")}
    gcol = "ra.grade" if "grade" in have else "''"
    races: dict = {}
    for rid, day, course, typ, hcap, going, dist, cls, region, grade in db.execute(
            f"SELECT ra.race_id, ra.date, ra.course, ra.type, ra.hcap, ra.going, ra.dist, ra.cls, ra.region, {gcol}"
            " FROM races2 ra WHERE ra.date >= '2013-01-01' AND ra.region IN ('GB', 'IRE')"):
        c = code(str(typ or ""))
        if c not in codes:
            continue
        races[rid] = (day[:10], course, c, int(hcap or 0), going_side(going), _num(dist), level(cls, grade, region))
    runners: dict = {}
    by_horse: dict = {}
    for rid, hid, horse, pos, nf in db.execute("SELECT race_id, horse_id, horse, pos, nf FROM runs"):
        if rid not in races:
            continue
        runners.setdefault(rid, []).append((hid, pos if not nf else None))
        by_horse.setdefault(hid, []).append((races[rid][0], rid, pos if not nf else None, horse))
    wins: dict = {}
    for hid, lst in by_horse.items():
        lst.sort()
        w = [(d, races[rid][6]) for d, rid, pos, _h in lst if pos == 1 and races[rid][6] is not None]
        if w:
            wins[hid] = w
    trip = 2.0 if codes == "F" else 4.0
    out = []
    for hid, lst in by_horse.items():
        for i, (day, rid, pos, horse) in enumerate(lst):
            if day < "2016-01-01":
                continue
            t = races[rid]
            lv = t[6]
            if lv is None or lv > 7:  # GB Class 1-3 and graded only
                continue
            hit = bf.get((day, _bfnorm(_clean_course(t[1] or "")), _bfnorm(horse or "")))
            per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
            if not hit or per is None:
                continue
            tday = _date.fromisoformat(day)
            sim, anyc = set(), set()
            for pday, prid, ppos, _h in lst[max(0, i - recent):i]:
                if ppos is None or (tday - _date.fromisoformat(pday)).days > max_days:
                    continue
                pr = races[prid]
                similar = (pr[2] == t[2] and pr[4] == t[4] and pr[5] is not None and t[5] is not None
                           and abs(pr[5] - t[5]) <= trip)
                for bid, bpos in runners.get(prid, []):
                    if bid == hid or bpos is None or bpos <= ppos:
                        continue
                    bw = wins.get(bid)
                    if not bw:
                        continue
                    j = bisect_left(bw, (pday + "~", 0))  # wins strictly after the race where A beat B
                    if any(wd < day and wl <= lv for wd, wl in bw[j:]):
                        anyc.add(bid)
                        if similar:
                            sim.add(bid)
            p10, bsp, won = hit
            out.append((per, lv, t[3], len(sim), len(anyc), p10, bsp, won))
    return out


def run(hist, codes: str = "HCB") -> str:
    rows = [r for r in collect(hist, codes) if r[6] <= 50]
    if not rows:
        return "No Betfair history matched to Class 1-3 / graded races - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        k = (r[0], _band(r[6]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r[7]
        a[1] += 1 / r[6]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 40:
            return f"n{n} (too few)"
        w = sum(r[7] for r in g)
        adj = sum(rate.get((r[0], _band(r[6])), 1.0) / r[6] for r in g)
        g10 = [r for r in g if r[5]]
        r10 = (sum(((r[5] - 1) * 0.98) if r[7] else -1 for r in g10) / len(g10)) if g10 else 0.0
        rb = sum(((r[6] - 1) * 0.98) if r[7] else -1 for r in g) / n
        z = (w - adj) / math.sqrt(max(sum(rate.get((r[0], _band(r[6])), 1.0) / r[6] * (1 - 1 / r[6]) for r in g), 1e-9))
        return (f"n{n:<6} won {w:<4} vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10-min {r10:+.1%}"
                f" · at BSP {rb:+.1%}")
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"COLLATERAL FORM · {lab} · GB Class 1-3 + graded races 2016-26",
           "A 'line' = a rival this horse BEAT in one of its last 4 runs (within 2 years) that has SINCE WON at "
           "today's level or higher, before today.",
           "'similar' = that run was the same race type, same going side, trip within "
           f"{'2' if codes == 'F' else '4'}f of today. 'vs same price' >1 = wins more than its price says", "",
           "EVERY RUNNER         " + block(rows), "", "SIMILAR-CONDITIONS LINES:"]
    for lo, hi, lab2 in ((0, 0, "none"), (1, 1, "1 line"), (2, 2, "2 lines"), (3, 99, "3+ lines"), (1, 99, "any (1+)")):
        out.append(f"  {lab2:10} " + block([r for r in rows if lo <= r[3] <= hi]))
    out += ["", "ANY-CONDITIONS LINES (for comparison):"]
    for lo, hi, lab2 in ((0, 0, "none"), (1, 1, "1 line"), (2, 99, "2+ lines")):
        out.append(f"  {lab2:10} " + block([r for r in rows if lo <= r[4] <= hi]))
    out.append("  any line but NOT in similar conditions " + block([r for r in rows if r[4] >= 1 and r[3] == 0]))
    out += ["", "1+ SIMILAR LINES BY LEVEL:"]
    names = {1: "Grade 1", 2: "Grade 2", 3: "Grade 3", 4: "Listed", 5: "Class 1 (ungraded)", 6: "Class 2",
             7: "Class 3"}
    for lv, name in names.items():
        g = [r for r in rows if r[1] == lv]
        if g:
            out.append(f"  {name:19} 1+ lines " + block([r for r in g if r[3] >= 1]))
            out.append(f"  {'':19} none     " + block([r for r in g if r[3] == 0]))
    out += ["", "1+ SIMILAR LINES: handicap vs not, and by BSP:"]
    sim = [r for r in rows if r[3] >= 1]
    out.append("  handicap      " + block([r for r in sim if r[2]]))
    out.append("  non-handicap  " + block([r for r in sim if not r[2]]))
    for lo, hi, lab2 in ((1, 3, "under 2/1"), (3, 6, "2/1-5/1"), (6, 11, "5/1-10/1"), (11, 51, "10/1+")):
        out.append(f"  {lab2:13} " + block([r for r in sim if lo <= r[6] < hi]))
    out += ["", "1+ SIMILAR LINES BY PERIOD (does it hold every era?):"]
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  {name}  " + block([r for r in sim if r[0] == i]))
    return "\n".join(out)
