"""Harry 27 Dec: 'we need different models for different grade of race - a class 4-5 model and a class 2-3 and class 1'.

Rule L is one model for every GB jumps handicap. Here are three, made the same way with the same figures (2016-23, levelled on 2024), each learning ONLY
from its own grade. Class 1 takes in Listed and graded handicaps. Irish races have no class, so this is GB only.

JUDGED one grade at a time, written down before running, on 2025, against rule L exactly as it runs live in THE SAME RACES:
  1. PRICE  closer to Betfair SP than rule L (20/1 or shorter) on both halves of the tracks, and overall by more than the give or take
  2. BETS   6pm price 25%+ above ours, 20/1 or shorter: 100+ on each half (or TOO FEW), worth over 0 by more than the give or take on both, and worth at
            least as much a bet as rule L's on both
Both, or that grade stays with rule L. A grade that passes gets one look at 2026 (BB_FINAL=1; rule L's own 2026 has been seen, so the live paper list counts more).
Prices up to 30/1 are the next test, on their own."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import bspguess, ownlive, ownsp, steam
from .backed import halves
from .bspguess import MAXP, MIN_N
from .oldform import report

GRADES = (("CLASS 4-5", 8, 9), ("CLASS 2-3", 6, 7), ("CLASS 1", 1, 5))   # formlines.level: graded 1-3, Listed 4, then Class 1 = 5 ... Class 5 = 9
ENOUGH = 300                                                             # races to learn from; under this there's nothing to fit


def part(d: dict, m: np.ndarray) -> dict:
    e = {k: v[m] for k, v in d.items()}
    e["ids"] = np.unique(e["ids"], return_inverse=True)[1]
    return e


def learnt(d: dict, lo: int, hi: int, f: Path) -> dict | None:
    """This grade's own model; made once, then kept."""
    if f.exists():
        m = json.loads(f.read_text())
        if m.get("grades") == [lo, hi]:
            return m
    ok = ownsp.whole(d)
    if min(len(set(d["race"][ok & (d["year"] <= 2023)])), 10 * len(set(d["race"][ok & (d["year"] == 2024)]))) < ENOUGH:
        return None
    m = ownsp.fit(part(d, d["year"] <= 2024)) | dict(grades=[lo, hi])
    f.write_text(json.dumps(m))
    return m


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    d = ownsp.table(hist_path, base, last=f"{y + 1}-01-01")
    cls = d["X"][:, ownsp.BASE.index("cls")]
    one = ownlive.model(hist_path, base)
    print(f"  the bookies' prices, GB {y}", flush=True)
    b, _w = bspguess.load(hist_path, base, y)
    b = {k: v for k, v in b.items() if k not in ("now", "X", "F")}
    out, verdict = [], []
    for name, lo, hi in GRADES:
        e = part(d, (cls >= lo) & (cls <= hi))
        past = len(set(e["race"][e["year"] <= 2023]))
        print(f"  learning {name}: {past} races", flush=True)
        m = learnt(e, lo, hi, Path(base) / f"value_model_{name.lower().replace(' ', '_')}.json")
        now = part(e, e["year"] == y)
        if m is None or not len(now["race"]):
            out.append(f"{name}: only {past} races to learn from - not enough")
            verdict.append((name, "TOO FEW"))
            continue
        ours, new = ownsp.apply(one, now), ownsp.apply(m, now)
        mine = np.isin(b["race"], list(set(now["race"])))
        bb = {k: v[mine] for k, v in b.items()}
        t, price, bets, _i = report(now, ours, new, None, None, bb, f"{name}, {y} (learnt from {past} races)", f"{name.lower()} model")
        out.append(t + f"\n  leans on most: {' · '.join(m['top'][:6])}")
        at = dict(zip(zip(now["race"], now["horse"]), new))
        p = np.array([at.get(k, np.inf) for k in zip(bb["race"], bb["horse"])])
        J, held = (bb["best"] <= MAXP) & (bb["best"] >= ownsp.EDGE * p), halves(bb["course"])
        few = min((J & held).sum(), (J & ~held).sum()) < MIN_N
        verdict.append((name, "TOO FEW" if few else "PASSED" if price and bets else "FAILED - stays with rule L"))
    known = (cls >= 1) & (cls <= 9)
    out.append(f"left out, no class or Class 6: {len(set(d['race'][~known & (d['year'] == y)]))} races")
    out.append("JUDGED (a better price AND better bets than rule L in the same races):\n" + "\n".join(f"  {n}: {v}" for n, v in verdict))
    return (ownsp.opened(hist_path, "--classmodels") + "\n" if steam.FINAL else "") + "\n\n".join(out)
