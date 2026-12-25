"""Harry 25 Dec: 'what would the ROI be backing anything above the Betfair price expected from our model at the off, as long as it's not a
massive drift'.

Rule L's own prices, exactly as they are (form only, learnt 2016-23, levelled 2024), against Betfair SP itself. No bookie price anywhere, so every GB
jumps handicap in the year counts. Real profit at £1 a bet at SP, 2% commission off every win.

JUDGED, written down before running, on 2025: SP 10% to 50% above our price, 20/1 or shorter (over 50% = a massive drift, left alone). On BOTH halves of
the tracks: 100+ bets and a profit by more than the give or take. 2026 is opened once (BB_FINAL=1), only if it passes. Everything else is to look at.

One catch even if it works: SP isn't known until the off, so live it would have to go by the price in the last minutes."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import ownlive, ownsp, steam
from .backed import halves
from .bspguess import MAXP, MIN_N
from .market2h import give_take
from .shorten import COMM

LOW, HIGH = 1.10, 1.50


def profit(bsp: np.ndarray, won: np.ndarray) -> np.ndarray:
    return np.where(won, (bsp - 1) * (1 - COMM), -1.0)


def report(sp: np.ndarray, bsp: np.ndarray, won: np.ndarray, race: np.ndarray, course: np.ndarray, year: int) -> str:
    held, gap, ok, p = halves(course), bsp / sp, bsp <= MAXP, profit(bsp, won)
    J = ok & (gap >= LOW) & (gap <= HIGH)

    def half(m):
        return f"{p[m].mean():+.1%} (give or take {give_take(p[m], race[m]):.1%}, n{int(m.sum())})" if m.sum() >= 30 else f"too few (n{int(m.sum())})"

    def row(lab, m):
        return (f"  {lab}\n     ROI: test {half(m & ~held)} · held-back {half(m & held)}"
                + (f" · both {p[m].mean():+.1%} · {int(won[m].sum())} won v {(1 / bsp[m]).sum():.1f} expected" if m.any() else ""))
    out = [f"BACKING AT BETFAIR SP WHEN IT'S ABOVE OUR OWN PRICE - GB jumps handicaps {year}, {len(set(race))} races, {len(bsp)} horses · £1 a bet, 2% commission taken off · 20/1 or shorter",
           row("EVERY HORSE", ok), "",
           row(f"JUDGED: SP 10-50% above our price ({J.sum() / max(len(set(race)), 1):.1f} a race)", J), "\n  TO LOOK AT ONLY:"]
    for lab, m in (("SP under our price", gap < 1), ("SP 0-10% above", (gap >= 1) & (gap < LOW)), ("SP 10-25% above", (gap >= LOW) & (gap < 1.25)),
                   ("SP 25-50% above", (gap >= 1.25) & (gap <= HIGH)), ("SP 50%+ above (the massive drifts)", gap > HIGH)):
        out.append(row(lab, ok & m))
    a, b = J & ~held, J & held
    if min(a.sum(), b.sum()) < MIN_N:
        verdict = f"TOO FEW TO JUDGE ({int(a.sum())} test, {int(b.sum())} held-back; needs {MIN_N} on each)"
    else:
        good = [p[q].mean() > give_take(p[q], race[q]) for q in (a, b)]
        verdict = ("PASSED" if all(good) else "FAILED") + " · a profit by more than the give or take: " + " · ".join(f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), good))
    return "\n".join(out + ["\nJUDGED: " + verdict])


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    m = ownlive.model(hist_path, base)
    d = ownsp.table(hist_path, base, first=f"{y}-01-01", last=f"{y + 1}-01-01")
    if not len(d["race"]):
        return f"No races for {y}."
    sp, k = ownsp.apply(m, d), ownsp.whole(d)
    db = sqlite3.connect(hist_path, timeout=60)
    first = set(db.execute("SELECT ru.race_id, ru.horse_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.pos=1 AND COALESCE(ru.nf,0)=0 AND ra.date >= ? AND ra.date < ?",
                           (f"{y}-01-01", f"{y + 1}-01-01")))
    db.close()
    won = np.array([x in first for x in zip(d["race"], d["horse"])], bool)
    txt = report(sp[k], d["bsp"][k], won[k], d["race"][k], d["course"][k], y)
    return (ownsp.opened(hist_path, "--atoff") + "\n" if steam.FINAL else "") + txt
