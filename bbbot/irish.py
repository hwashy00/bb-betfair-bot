"""Harry 24 Dec: 'why no Irish' - rule L in Irish handicap hurdles and chases.

The same method and figures as ownsp.py, but its OWN model, learnt on Irish handicaps only: Betfair SP 2016-23, levelled on 2024, tried on
17 March - December 2025 against 6pm night-before bookie prices. (Irish races have no class in the data, so that figure is blank.)

JUDGED, written down before running. A bet = bookie price 25%+ bigger than ours, 20/1 or shorter. It needs BOTH, on BOTH halves of the tracks:
  1. at the best price anywhere: 100+ bets a half, worth over 0 against SP by more than the give or take (rule L's bar);
  2. at the main bookies one at a time (the ones on the rule L list, every bet at every one of them averaged): the same. This is what caught
     out the non-handicaps - a price that only one small firm has isn't much use.
If it passes, BB_FINAL=1 opens 2026 once for it."""
from __future__ import annotations

import hashlib

import numpy as np

from . import bspguess, ownsp, steam
from .bspguess import MAXP, MIN_N, value
from .market2h import give_take
from .ownlive import _KEY
from .ownsp import EDGE

WHAT = "IRISH handicap hurdles and chases"


def main_bookies(b: dict, sp: np.ndarray, edge: float = EDGE, lo: float = 1.0, hi: float = MAXP) -> tuple[list, list]:
    """Prices over lo, up to hi. (lines to print, [passed on test tracks, passed on held-back]) - each main bookie's own bets, pooled."""
    v, race, held, who = [], [], [], []
    for k, (now, ours) in enumerate(zip(b["now"], sp)):
        if ours != ours:
            continue
        h = int(hashlib.md5(b["course"][k].encode()).hexdigest(), 16) % 2 == 0
        for nm, p in now.items():
            bk = _KEY.get(nm.lower().replace(" ", ""))
            if bk and lo < p <= hi and p >= edge * ours:
                v.append(float(value(np.array([p]), np.array([b["bsp"][k]]))[0]))
                race.append(b["race"][k])
                held.append(h)
                who.append((b["race"][k], b["horse"][k]))
    v, race, held = np.array(v, float), np.array(race, object), np.array(held, bool)
    out, good = [], []
    for lab, m in (("test", ~held), ("held-back", held)):
        n = len({w for w, x in zip(who, m) if x})      # different horses, not the same one at ten bookies
        if n < MIN_N:
            out.append(f"{lab} too few ({n} horses)")
            good.append(False)
            continue
        gt = give_take(v[m], race[m])                  # one race counts as one piece of evidence, however many bookies were big
        out.append(f"{lab} {v[m].mean():+.1%} (give or take {gt:.1%}, {n} horses, {int(m.sum())} prices)")
        good.append(bool(v[m].mean() > gt))
    return out, good


def run(hist_path: str, base) -> str:
    d = ownsp.table(hist_path, base, last="2027-01-01" if steam.FINAL else "2026-01-01", region="IRE")
    ok = ownsp.whole(d)
    print("  races to learn from: " + " · ".join(f"{y} {len(set(d['race'][ok & (d['year'] == y)]))}" for y in range(2016, 2025)), flush=True)
    print("  learning", flush=True)
    sp, top = ownsp.price_all(d)
    ours = {(r, h): p for r, h, p in zip(d["race"], d["horse"], sp)}
    del d
    print("  our prices are made - now reading the bookies'", flush=True)
    b, why = bspguess.load(hist_path, base, region="IRE")
    sp = np.array([ours.get((r, h), np.nan) for r, h in zip(b["race"], b["horse"])], float)
    txt = ownsp.report(b, sp, why, top, WHAT)
    if "\nJUDGED:\n" not in txt:
        return txt                                     # not enough to go on: the locked year isn't used up
    body, first = txt.split("\nJUDGED:\n")
    lines, good = main_bookies(b, sp)
    one = first.strip().startswith("PASSED")
    txt = (body + "\nJUDGED:\n  1. best price anywhere: " + first.strip() + "\n  2. main bookies one at a time: " + ("PASSED" if all(good) else "FAILED") + " · worth: "
           + " · ".join(lines) + "\n  OVERALL: " + ("PASSED" if one and all(good) else "FAILED"))
    if steam.FINAL:
        txt = ownsp.opened(hist_path, "--irishsp") + "\n" + txt.replace("tried on 2025 against", "FINAL CHECK on 2026 against")
    return txt
