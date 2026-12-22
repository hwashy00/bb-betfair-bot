"""Harry 22 Dec: BACK IN THE RIGHT CONDITIONS. 'Running over the wrong trip, back at the right distance - or been running
on good when it wants soft and is now soft.' Does the money come for them in the last hour?

Written down before running, all from the horse's own jumps form before today:
  TRIP    won within 1.5f of today's trip · its last 2 runs were both 3f+ away from today's trip · won neither
  GROUND  soft or heavy today · has won on soft / heavy, and more often than on good or quicker · last run on good or
          quicker, the one before not on soft either · won neither
Handicaps, 20/1 or shorter. Move score = 1-hour price / Betfair SP (1.25 = took 10.0 about an 8.0 chance). Compared with
the other handicappers at the same type of track IN THE SAME PRICE BAND. Races where a horse came out in the last hour
are binned: the 1-hour prices of those that ran then add up to well under 100%.
2025 (from 17 March) uses the proper Betfair price; 2016-24 only has the last price traded about then - good enough to see
which way it points, not for profit. 2026 is locked."""
from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict

import numpy as np

from . import steam
from .bftest import _norm
from .shorten import COMM, worth
from .tenam import START

BANDS = (4, 7, 13, 21)


def flags(prev: list, dist, going) -> tuple[bool, bool]:
    """prev = the horse's earlier jumps runs, oldest first: (dist, going 0-4 or -1, won). -> (trip, ground)"""
    if len(prev) < 3 or prev[-1][2] or prev[-2][2]:
        return False, False
    trip = bool(dist) and all(x[0] and abs(x[0] - dist) >= 3 for x in prev[-2:]) and any(
        x[2] and x[0] and abs(x[0] - dist) <= 1.5 for x in prev[:-2])
    soft, quick = sum(x[2] and x[1] >= 3 for x in prev), sum(x[2] and 0 <= x[1] <= 1 for x in prev)
    ground = going >= 3 and 0 <= prev[-1][1] <= 1 and 0 <= prev[-2][1] <= 2 and soft >= 1 and soft > quick
    return trip, bool(ground)


def load(hist_path: str, base) -> dict:
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    new = {(r, h): p for r, h, p in sqlite3.connect(str(base / "odds10.sqlite"), timeout=60).execute(
        "SELECT race_id, horse_id, ex60 FROM p10 WHERE ex60 > 1")}
    db = sqlite3.connect(hist_path, timeout=60)
    old = {}
    for y in range(2016, 2026):  # a year at a time, so the live bot is never kept waiting
        for d, nm, p in db.execute("SELECT day, name, p60 FROM bfhist WHERE day >= ? AND day < ? AND p60 > 1 AND a60 <= 15",
                                   (f"{y}-01-01", f"{y + 1}-01-01")).fetchall():
            old[(int(d.replace("-", "")), _norm(nm))] = p
    db.close()
    rows, prev, last = [], [], None
    for hid, day, _off, rid, dist, go, won, hcap, grp, crs, horse, bsp in con.execute(
            "SELECT horse_id, date, off, race_id, dist, going5, won, hcap, shape, course, horse, bsp FROM features"
            " ORDER BY horse_id, date, off"):
        if hid != last:
            prev, last = [], hid
        go = -1 if go is None else go
        t, g = flags(prev, dist, go)
        d10 = str(day)[:10]
        p = new.get((rid, hid)) if d10 >= START else old.get((int(d10.replace("-", "")), _norm(horse or "")))
        rows.append((rid, d10, str(crs), str(grp or "").split("-")[0], bool(hcap), t, g, p or 0.0, bsp or 0.0, won == 1))
        prev.append((dist, go, won == 1))
        if len(prev) > 60:
            prev.pop(0)
    con.close()
    c = list(zip(*rows)) if rows else [[]] * 10
    d = dict(race=np.array(c[0]), day=np.array(c[1]), course=np.array(c[2]), grp=np.array(c[3]), hcap=np.array(c[4], bool),
             trip=np.array(c[5], bool), ground=np.array(c[6], bool), p=np.array(c[7], float), bsp=np.array(c[8], float),
             won=np.array(c[9], bool))
    d["new"] = d["day"] >= START
    _u, ri = np.unique(d["race"], return_inverse=True)
    n = np.bincount(ri)
    priced = np.bincount(ri, weights=d["p"] > 1)
    book = np.bincount(ri, weights=np.where(d["p"] > 1, 1 / np.maximum(d["p"], 1.0), 0))
    # a late non-runner: everyone who ran is priced, but together they fall well short of 100%
    whole = priced == n
    d["binned"] = np.where(d["new"], ~whole[ri] | (book[ri] < 0.98), whole[ri] & (book[ri] < 0.93))
    d["late_nr"] = whole[ri] & (book[ri] < 0.98)
    return d


def matched(d: dict, m: np.ndarray, pool: np.ndarray) -> tuple:
    """(move score of m, of the pool at the same prices, give-or-take on the difference)."""
    r = d["p"] / np.maximum(d["bsp"], 1.01)
    r = np.minimum(r, 3.0)
    band = np.searchsorted(BANDS, d["p"], side="left")
    k = m.sum()
    exp = var = 0.0
    for b in range(len(BANDS)):
        x, y = m & (band == b), pool & (band == b)
        if x.sum() and y.sum() > 1:
            exp += x.sum() / k * r[y].mean()
            var += (x.sum() / k) ** 2 * r[y].var() / y.sum()
    return r[m].mean(), exp, 2 * np.sqrt(r[m].var() / k + var)


def report(d: dict) -> str:
    held = np.array([hashlib.md5(c.encode()).hexdigest() for c in d["course"]]) if len(d["course"]) else np.array([])
    held = np.array([int(x, 16) % 2 == 0 for x in held], bool)
    use = d["hcap"] & (d["p"] > 1) & (d["p"] <= 21) & (d["bsp"] > 1)
    y26 = np.array([x[:4] == "2026" for x in d["day"]], bool)
    use &= y26 if steam.FINAL else ~y26
    either = d["trip"] | d["ground"]
    w = np.where(use, worth(np.maximum(d["p"], 1.01), np.maximum(d["bsp"], 1.01)), 0.0)
    pl = np.where(d["won"], (d["p"] - 1) * (1 - COMM), -1.0)
    ok = use & ~d["binned"]

    def line(lab, m, pool, money=True):
        if m.sum() < 20:
            return f"  {lab}: n{int(m.sum())} - too few to say"
        a, e, g = matched(d, m, pool)
        s = f"  {lab}: n{int(m.sum())} · move score {a:.3f} v {e:.3f} for others at the same price ({a - e:+.3f}, give or take {g:.3f})"
        if money:
            s += f"\n     worth {w[m].mean():+.1%} against SP after commission · actual profit {pl[m].mean():+.1%}"
        return s
    gal = ok & d["new"] & (d["grp"] == "galloping")
    raced = use & d["new"] & (d["grp"] == "galloping")
    out = ["BACK IN THE RIGHT CONDITIONS - handicaps, 20/1 or shorter, 1 hour before the off · TRIP: a winner at today's trip whose "
           "last 2 runs were 3f+ away from it · GROUND: wants soft, ran on good last time, soft or heavy today · won neither of "
           "its last 2 · move score = 1-hour price / Betfair SP (over about 1.02 makes money)",
           f"  galloping handicappers {'2026' if steam.FINAL else 'March-December 2025'}: {int(raced.sum())} · binned for a likely "
           f"late non-runner {int((raced & d['late_nr']).sum())}, for a missing price {int((raced & d['binned'] & ~d['late_nr']).sum())}",
           "\nGALLOPING TRACKS, proper 1-hour price:"]
    pool = gal & ~either
    out.append(line("JUDGED: either one - test tracks", gal & either & ~held, pool & ~held))
    out.append(line("JUDGED: either one - HELD-BACK", gal & either & held, pool & held))
    out.append(line("back at the right TRIP", gal & d["trip"], pool))
    out.append(line("back on the right GROUND", gal & d["ground"], pool))
    better = tot = 0
    for c in np.unique(d["course"][gal & either]) if (gal & either).any() else []:
        m = gal & either & (d["course"] == c)
        if m.sum() >= 5:
            a, e, _g = matched(d, m, pool)
            tot, better = tot + 1, better + (a > e)
    out.append(f"  better than others at the same price at {better} of {tot} tracks (5+ horses each)")
    out.append("\nOTHER TRACKS, proper 1-hour price:")
    for g in ("sharp", "stiff"):
        x = ok & d["new"] & (d["grp"] == g)
        out.append(line(f"{g} - either one", x & either, x & ~either))
    if not steam.FINAL:
        out.append("\nOLDER YEARS, galloping tracks, last price traded (does it point the same way?):")
        for y in range(2016, 2025):
            x = ok & ~d["new"] & (d["grp"] == "galloping") & np.array([z[:4] == str(y) for z in d["day"]], bool)
            out.append(line(str(y), x & either, x & ~either, money=False))
        x = ok & ~d["new"] & (d["grp"] == "galloping")
        out.append(line("all of them", x & either, x & ~either, money=False))
    return "\n".join(out)
