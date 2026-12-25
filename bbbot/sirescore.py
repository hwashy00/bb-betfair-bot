"""Harry 24 Dec: 'did you score the sire's pedigree? Go into the sire and see if its produce runs well at early age, at the moment, track
and distance.'

For every runner in a GB non-handicap over jumps, how have its SIRE'S runners done over jumps, from races before today's:
  at this age · in their first three runs over jumps · in the last 12 months · at this very track · at this kind of track · at this
  distance (half-mile bands) · all of it together.
A run is scored by how much of the field it beat (won = 100%, last or didn't finish = 0%), so every run counts and not just the winners.
Small numbers are pulled back towards the sire's usual figure, and a sire with few runners towards average.

Same model, same races, same bar as bredfor.py (--breeding): with and without the sire score, on 2025.
JUDGED, written down before running: closer to SP on BOTH halves of the tracks and overall by more than the give or take, AND the bets worth
over 0 by more than the give or take on both. This is the third go at these races on 2025, so a pass only earns ONE look at 2026."""
from __future__ import annotations

import math
import sqlite3
from collections import deque
from datetime import date

import numpy as np

from . import bredfor
from .courses import _clean, detail
from .factors import code
from .featuretable import trip_band
from .market2h import give_take

NAMES = ["sire: all his runners", "sire: at this age", "sire: first three runs over jumps", "sire: last 12 months", "sire: at this track", "sire: at this kind of track",
         "sire: at this distance", "sire: hurdles or fences like today", "sire score", "sire: how many runs"]
SCORE = NAMES.index("sire score")
PULL, AVG = 25.0, 0.45


class _Sire:
    __slots__ = ("n", "s", "by", "late", "ls")

    def __init__(self):
        self.n, self.s, self.by, self.late, self.ls = 0, 0.0, {}, deque(), 0.0

    def usual(self) -> float:
        return (self.s + PULL * AVG) / (self.n + PULL)

    def at(self, key) -> float:
        """How they do in this spot against their own usual figure."""
        n, s = self.by.get(key, (0, 0.0))
        return (s - n * self.usual()) / (n + PULL)

    def lately(self, day: int) -> float:
        while self.late and day - self.late[0][0] > 365:
            self.ls -= self.late.popleft()[1]
        return (self.ls - len(self.late) * self.usual()) / (len(self.late) + PULL)

    def add(self, v: float, day: int, keys):
        self.n, self.s = self.n + 1, self.s + v
        self.late.append((day, v))
        self.ls += v
        for k in keys:
            n, s = self.by.get(k, (0, 0.0))
            self.by[k] = (n + 1, s + v)


def age_band(a) -> int:
    try:
        return min(max(int(float(a)), 3), 8)
    except (TypeError, ValueError):
        return 0


class Book:
    """Reads every race in order; keeps the running sire figures, and the young-horse table for the end of the report."""

    def __init__(self):
        self.sires: dict = {}

    def figures(self, hist_path: str, d: dict, ped: dict, last: str, extra=()) -> np.ndarray:
        """extra: runners in races still to come (same columns as the query): figures only, never learnt from."""
        db = sqlite3.connect(hist_path, timeout=60)
        at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
        out = np.full((len(at), len(NAMES)), np.nan, np.float32)
        runs: dict = {}

        def flush(rs, learn=True):
            if not rs:
                return
            c = code(str(rs[0][3] or ""))
            if c not in ("H", "C"):
                return
            day, crs, tb = date.fromisoformat(str(rs[0][2])[:10]).toordinal(), _clean(str(rs[0][4] or "")), trip_band(rs[0][5])
            shape = detail(crs, "Hurdle")
            spot = [("track", crs), ("kind", shape), ("trip", tb), ("code", c)]
            for x in rs:
                i = at.get((x[0], x[1]))
                s = self.sires.get((ped.get(x[1]) or ("",))[0])
                if i is None or s is None or s.n < 10:
                    continue
                early = s.at(("early",)) if runs.get(x[1], 0) < 3 else 0.0
                v = [s.usual(), s.at(("age", age_band(x[8]))), early, s.lately(day)] + [s.at(k) for k in spot]
                out[i] = v + [sum(v), math.log(s.n)]
            for x in rs if learn else ():
                who = (ped.get(x[1]) or ("",))[0]
                n = runs[x[1]] = runs.get(x[1], 0) + 1
                if who and len(rs) > 1:
                    v = 0.0 if x[7] or x[6] is None else max(0.0, (len(rs) - x[6]) / (len(rs) - 1))
                    a = age_band(x[8])
                    self.sires.setdefault(who, _Sire()).add(v, day, spot + [("age", a)] + ([("early",)] if n <= 3 else [])
                                                            + ([("young", x[6] == 1 and not x[7])] if 3 <= a <= 5 and n <= 3 else []))
        cur, batch = None, []
        for x in db.execute("SELECT ra.race_id, ru.horse_id, ra.date, ra.type, ra.course, ra.dist, ru.pos, ru.nf, ru.age FROM runs ru JOIN races2 ra USING(race_id)"
                            " WHERE ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id", (last,)):
            if x[0] != cur:
                flush(batch)
                cur, batch = x[0], []
            batch.append(x)
        flush(batch)
        db.close()
        todo: dict = {}
        for x in extra:
            todo.setdefault(x[0], []).append(x)
        for rs in todo.values():
            flush(rs, learn=False)
        return out

    def young(self, least: int = 60) -> str:
        rows = []
        for who, s in self.sires.items():
            (wn, ws), (ln, ls) = s.by.get(("young", True), (0, 0.0)), s.by.get(("young", False), (0, 0.0))
            if wn + ln >= least:
                rows.append(((ws + ls) / (wn + ln), who, wn + ln, wn))
        rows.sort(reverse=True)
        if len(rows) < 6:
            return ""
        show = lambda z: [f"  {w.title()}: beat {v:.0%} of the field on average · {k} wins from {n} runs ({k / n:.0%})" for v, w, n, k in z]  # noqa: E731
        m = min(12, len(rows) // 2)
        return "\n".join([f"\n\nSIRES WHOSE YOUNGSTERS START BEST (aged 3-5, first three runs over jumps, {least}+ runs, all races; not judged)", *show(rows[:m]),
                          "... AND WORST", *show(rows[-min(6, m):])])


def table(d: dict, old: np.ndarray, bsp: np.ndarray, few: np.ndarray) -> list:
    """Do the runners of sires who score well in each way go off shorter than we say?"""
    out, r = [], np.minimum(old / bsp, 3)
    usual = r[few].mean() if few.any() else 1.0
    for k in (SCORE, 1, 2, 3, 4, 5, 6):
        x = d["P"][:, k]
        ok = few & ~np.isnan(x) & ((d["runs"] < 3) if k == 2 else True)
        if ok.sum() < 90:
            continue
        lo, hi = np.quantile(x[ok], [1 / 3, 2 / 3])
        bits = []
        for w, m in (("best third", ok & (x >= hi)), ("worst third", ok & (x <= lo))):
            v = r[m].mean() - usual
            bits.append(f"{w} {abs(v):.0%} {'shorter' if v > 0 else 'bigger'} (give or take {give_take(r[m], d['race'][m]):.0%}, n{int(m.sum())})")
        out.append(f"  {NAMES[k].replace('sire: ', '').replace('sire score', 'EVERYTHING TOGETHER')}: " + " · ".join(bits))
    return out or ["  too few"]


def run(hist_path: str, base) -> str:
    k = Book()
    return bredfor.run(hist_path, base, k.figures, NAMES, "sire score", table, "--sirescore", SCORE, k.young)
