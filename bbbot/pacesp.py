"""Harry 23 Dec: '2025, run rule L and see what the BSP difference was, then run rule L and the pace set-up combined - do we get a
bigger edge?'

Rule L's price is untouched (the saved model). On top of it goes the race set-up as Harry reads it, known before the race: how the horse
usually runs (its last runs' comments), how many leaders there are (none / one / two or more), sharp track or not, small field. What each
set-up does to Betfair SP COMPARED WITH OUR PRICE is learnt on half the tracks in 2025 and used on the other half, then swapped. Races
where fewer than 7 in 10 runners have a known style keep Rule L's price.

JUDGED, written down before running, on races where pace is known: on BOTH halves the price is closer to SP than Rule L's, and the
bets are worth at least as much; and closer overall by more than the give or take. If it passes, BB_FINAL=1 learns on all of 2025
and checks 2026 once: that year has been opened for Rule L, but never for pace."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import date

import numpy as np

from . import bspguess, ownlive, ownsp, steam
from .bspguess import MAXP, value
from .courses import _clean
from .courses import group as _group
from .factors import code
from .harryread import pace, style
from .market2h import give_take
from .shorten import ridge

PACES = ("weak", "lone leader", "strong")
STYLES = ("F", "P", "M", "H")
WORDS = {"F": "leader", "P": "handy", "M": "midfield", "H": "held up"}
SMALL = 8
CELLS = [(p, s, k) for p in PACES for s in STYLES for k in (0, 1)]


def sharp(course: str, hurdle: bool) -> bool:
    c = _clean(str(course or ""))
    return c == "Aintree" or _group(c, "Hurdle" if hurdle else "Chase") == "sharp"


def setups(hist_path: str, d: dict) -> tuple[np.ndarray, np.ndarray]:
    """(pace type per runner or None, usual style per runner or None), from runs before the race only."""
    db = sqlite3.connect(hist_path, timeout=120)
    past: dict = {}
    st = np.empty(len(d["race"]), object)
    days = dict(db.execute("SELECT race_id, date FROM races2 WHERE date >= '2025-01-01'"))
    for i, (r, h) in enumerate(zip(d["race"], d["horse"])):
        if h not in past:
            past[h] = sorted(((str(x[0])[:10], x[1]) for x in db.execute(
                "SELECT ra.date, ru.style, ra.type FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=?", (h,)) if code(str(x[2] or "")) in ("H", "C")),
                reverse=True)
        day = str(days.get(r, ""))[:10]
        st[i] = style([dict(style=s) for t, s in past[h] if t < day])
    db.close()
    pc = np.empty(len(st), object)
    for k in range(d["ids"].max() + 1 if len(st) else 0):
        m = np.flatnonzero(d["ids"] == k)
        if len(m):
            pc[m] = pace(list(st[m]))
    return pc, st


def design(pc, st, shp, field) -> np.ndarray:
    X = np.zeros((len(st), len(CELLS) + 2))
    for j, (p, s, k) in enumerate(CELLS):
        X[:, j] = (pc == p) & (st == s) & (shp == bool(k))
    X[:, -2] = (field <= SMALL) & (st == "H") & (pc != None)  # noqa: E711
    X[:, -1] = (field <= SMALL) & (st == "F") & (pc != None)  # noqa: E711
    return X


def learn(X, ours, bsp, ids, use) -> tuple:
    """How far SP's chance sits from ours for each set-up, against the rest of the race."""
    y = np.log(ours / np.maximum(bsp, 1.01))
    y = np.clip(y - (np.bincount(ids, y) / np.maximum(np.bincount(ids), 1))[ids], -2, 2)
    return ridge(X[use], y[use])


def adjusted(X, ours, ids, known, m) -> np.ndarray:
    """Rule L's prices moved by the set-up; every race still adds up to what it did before."""
    c, _y0, mu, sd = m
    a = np.where(known, ((X - mu) / sd) @ c, 0.0)
    p = 1 / ours
    q = p * np.exp(a)
    out = 1 / np.clip(q * (np.bincount(ids, p) / np.bincount(ids, q))[ids], 0.001, 0.95)
    return np.where(known, out, ours)


def report(d: dict, new: np.ndarray, b: dict, known: np.ndarray) -> str:
    """d: 2025 (or 2026) runners with ours, bsp, ids, pc, st, shp; b: night-before prices; new: our price with pace."""
    held = np.array([int(hashlib.md5(_clean(c).encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    ours, bsp, ids = d["ours"], d["bsp"], d["ids"]
    ok = ownsp.whole(d)
    err = lambda p: np.abs(np.log(p / np.maximum(bsp, 1.01)))  # noqa: E731
    base = ok & known & (np.minimum(ours, new) <= 21)
    gain = err(ours) - err(new)
    race = d["race"]
    out = ["RULE L ON ITS OWN v RULE L WITH THE PACE SET-UP - GB jumps handicaps, the same races and the same 6pm night-before bookie prices",
           f"  pace known in {len(set(race[known & ok]))} of {len(set(race[ok]))} races", "\nWHAT THE SET-UP DOES TO SP, compared with Rule L's price (shorter = the market likes it more than we did):"]
    for p in PACES:
        for k, lab in ((True, "sharp"), (False, "not sharp")):
            bits = []
            for s in STYLES:
                m = ok & (d["pc"] == p) & (d["st"] == s) & (d["shp"] == k) & (ours <= 21)
                if m.sum() >= 30:
                    x = np.mean(ours[m] / bsp[m]) - 1
                    bits.append(f"{WORDS[s]} {abs(x):.0%} {'shorter' if x > 0 else 'bigger'} (n{int(m.sum())})")
            out.append(f"  {p}, {lab}: " + (" · ".join(bits) or "too few"))

    def off(p, m):
        return f"{np.exp(np.median(err(p)[m])) - 1:.1%}"
    out.append("\n1. HOW FAR FROM THE REAL SP? (races where pace is known, 20/1 or shorter)")
    close = []
    for lab, h in (("test", ~held), ("held-back", held)):
        m = base & h
        close.append(gain[m].mean() if m.any() else -1.0)
        out.append(f"  {lab}: Rule L typically {off(ours, m)} out · with pace {off(new, m)} out · average miss {'smaller' if close[-1] > 0 else 'BIGGER'} by "
                   f"{abs(close[-1]) / max(err(ours)[m].mean(), 1e-9):.1%} (n{int(m.sum())})")
    sure = base.any() and gain[base].mean() > give_take(gain[base], race[base])
    at = {(r, h): i for i, (r, h) in enumerate(zip(race, d["horse"]))}
    ix = np.array([at.get((r, h), -1) for r, h in zip(b["race"], b["horse"])])
    keep = ix >= 0
    ix, best, sp, rc, won = ix[keep], b["best"][keep], b["bsp"][keep], b["race"][keep], b["won"][keep]
    L, P, kn, hb = ours[ix], new[ix], known[ix], held[ix]
    v, cap = value(best, sp), best <= MAXP
    A, B = cap & (best >= ownsp.EDGE * L), cap & (best >= ownsp.EDGE * P)

    def row(lab, m):
        def half(q):
            return f"{v[q].mean():+.1%} (give or take {give_take(v[q], rc[q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"
        return (f"  {lab}\n     worth: test {half(m & ~hb)} · held-back {half(m & hb)}" + (
            f"\n     went off shorter than taken {(sp[m] < best[m]).mean():.0%} · middle price {np.median(best[m]):.1f} -> SP {np.median(sp[m]):.1f} · "
            f"{int(won[m].sum())} won v {(1 / sp[m]).sum():.1f} expected" if m.any() else ""))
    out += ["\n2. THE BETS - best bookie price 25%+ above our price, 20/1 or shorter", "ALL RACES", row("RULE L on its own", A), row("RULE L + PACE", B),
            "RACES WHERE PACE IS KNOWN (judged)", row("RULE L on its own", A & kn), row("RULE L + PACE", B & kn), "WHAT PACE CHANGED",
            row("bets pace ADDED", B & ~A), row("bets pace TOOK OUT", A & ~B)]
    worth = [all((m & kn & h).sum() >= 30 for m in (A, B)) and v[B & kn & h].mean() >= v[A & kn & h].mean() for h in (~hb, hb)]
    yn = lambda x: "yes" if x else "NO"  # noqa: E731
    good = all(c > 0 for c in close) and sure and all(worth)
    out += ["\nJUDGED:", f"  closer to SP: test {yn(close[0] > 0)} · held-back {yn(close[1] > 0)} · by more than the give or take {yn(sure)}",
            f"  bets worth at least as much: test {yn(worth[0])} · held-back {yn(worth[1])}", "  " + ("PASSED - pace makes it better" if good else "FAILED - leave pace out")]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    fin = steam.FINAL
    d = ownsp.table(hist_path, base, first="2025-01-01", last="2027-01-01" if fin else "2026-01-01")
    d["ours"] = ownsp.apply(ownlive.model(hist_path, base), d)
    print("  Rule L's prices are made - now how every horse usually runs", flush=True)
    d["pc"], d["st"] = setups(hist_path, d)
    hur = d["X"][:, len(ownsp.BASE)] == 1
    d["shp"] = np.array([sharp(c, h) for c, h in zip(d["course"], hur)], bool)
    known = d["pc"] != None  # noqa: E711
    field = np.bincount(d["ids"])[d["ids"]]
    X, fit = design(d["pc"], d["st"], d["shp"], field), ownsp.whole(d) & known & (d["year"] == 2025)
    held = np.array([int(hashlib.md5(_clean(c).encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if fin:
        new = adjusted(X, d["ours"], d["ids"], known, learn(X, d["ours"], d["bsp"], d["ids"], fit))
        see = d["year"] == 2026
    else:
        a, z = (adjusted(X, d["ours"], d["ids"], known, learn(X, d["ours"], d["bsp"], d["ids"], fit & h)) for h in (held, ~held))
        new, see = np.where(held, z, a), np.ones(len(held), bool)   # each half priced by what the OTHER half taught it
    e = {k: (v[see] if isinstance(v, np.ndarray) and len(v) == len(see) else v) for k, v in d.items()}
    e["ids"] = np.unique(e["ids"], return_inverse=True)[1]
    print("  now the bookies' prices", flush=True)
    b, _why = bspguess.load(hist_path, base, 2026 if fin else 2025)
    txt = report(e, new[see], b, known[see])
    return (ownsp.opened(hist_path, "--pacesp") + "\n" if fin else "") + txt
