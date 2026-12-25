"""Harry 25 Dec: 'did it filter the juvenile stuff ... do we need to do each individually - check novice chases, see how Betfair prices novice
chases and reverse engineer'. Step 1: in which TYPE of GB jumps non-handicap is our price (novsp.py's model, learnt 2016-24) any good?

17 March 2025 - now, against 6pm night-before bookie prices. Both years have been looked at before in these races, so nothing here is proof: it
only PICKS a type. The proof is Ireland, where our price has never been tried on non-handicaps - 2025 first, then 2026 once - then paper bets.

THE PICK, written down before running. A type is picked only if all of these hold:
  our price is at least as close to SP as the bookies' (20/1 or shorter) · when we disagree, SP ends up at least halfway to ours ·
  50+ horses a main bookie had 25%+ bigger than us, and those prices, one bookie at a time, were worth over 0 against SP.
More than one: the one with the most bets. None: non-handicaps are left alone."""
from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import date

import numpy as np

from . import bspguess, nhguide, novsp, ownsp
from .bspguess import MAXP, value
from .market2h import give_take
from .ownlive import _KEY
from .ownsp import BASE, EDGE
from .tenam import START

TYPES = ("novice chases", "novice hurdles", "maiden hurdles", "juvenile hurdles", "mares' races", "Graded and Listed (not novices)", "everything else")
LEAST = 50


def kind(code: str, rtype: str, grade: str) -> str:
    r = str(rtype or "")
    if r == "juvenile":
        return TYPES[3]
    if r in ("novices'", "beginners'"):
        return TYPES[0] if code == "C" else TYPES[1]
    if r == "maiden" and code == "H":
        return TYPES[2]
    if grade:
        return TYPES[5]
    return TYPES[4] if r == "mares'" else TYPES[6]


def report(b: dict, sp: np.ndarray, new: np.ndarray, typ: np.ndarray, ire: dict) -> str:
    """b: night-before prices. sp: our price. new: first run over jumps. typ: type per runner. ire: {type: Irish races since START}."""
    bsp, race, ok = b["bsp"], b["race"], ~np.isnan(sp)
    small = ok & (np.minimum(sp, b["fair"]) <= MAXP)
    err = lambda p: np.abs(np.log(np.where(ok, p, 1.0) / bsp))  # noqa: E731
    e_us, e_bk = err(sp), err(b["fair"])
    x, w = np.log(np.where(ok, b["fair"] / sp, 1.0)), np.log(b["fair"] / bsp)
    who, v = [], []            # every main bookie's price that was 25%+ over ours
    for i in np.flatnonzero(ok):
        for nm, p in b["now"][i].items():
            if nm.lower().replace(" ", "") in _KEY and EDGE * sp[i] <= p <= MAXP:
                who.append(i)
                v.append(float(value(np.array([p]), bsp[i:i + 1])[0]))
    who, v = np.array(who, int), np.array(v, float)
    best = ok & (b["best"] <= MAXP) & (b["best"] >= EDGE * np.where(ok, sp, 1e9))
    vb = value(b["best"], bsp)
    out = ["WHICH TYPES OF NON-HANDICAP CAN WE PRICE? GB jumps, no hunter chases · our price from form alone v 6pm night-before bookie prices, both against Betfair SP",
           "  Both years have been seen before: this only picks what to try in Ireland. It proves nothing."]
    picks = []
    for t in TYPES + ("ALL OF THEM",):
        m = small & ((typ == t) | (t == "ALL OF THEM"))
        n = int(m.sum())
        out.append(f"\n{t.upper()}: {len(set(race[ok & ((typ == t) | (t == 'ALL OF THEM'))]))} races, {n} horses · first run over jumps {new[m].mean() if n else 0:.0%}"
                   + (f" · Irish races to try it on: {ire.get(t, 0)}" if t in TYPES else ""))
        if n < 100:
            out.append("  too few horses to say")
            continue
        us, bk = (float(np.exp(np.median(e[m])) - 1) for e in (e_us, e_bk))
        pull = float((x[m] * w[m]).sum() / max((x[m] ** 2).sum(), 1e-9))
        q = (typ[who] == t) | (t == "ALL OF THEM") if len(who) else np.zeros(0, bool)
        horses = len(set(who[q]))
        a = best & ((typ == t) | (t == "ALL OF THEM"))
        out += [f"  how far from SP: ours {us:.0%}, the bookies' {bk:.0%} · when we disagree, SP ends up {pull:.0%} of the way to ours",
                "  25%+ bigger than us, best price: " + (f"{vb[a].mean():+.1%} (give or take {give_take(vb[a], race[a]):.1%}, n{int(a.sum())})" if a.sum() >= 30 else f"too few (n{int(a.sum())})"),
                "  25%+ bigger than us, main bookies one at a time: " + (f"{v[q].mean():+.1%} (give or take {give_take(v[q], race[who[q]]):.1%}, {horses} horses)" if horses >= 30
                                                                         else f"too few ({horses} horses)")]
        if t in TYPES and us <= bk and pull >= 0.5 and horses >= LEAST and v[q].mean() > 0:
            picks.append((horses, t))
    out.append("\nTHE PICK: " + (f"{max(picks)[1].upper()} - try it in Ireland, 2025 first" + (" (also met the mark: " + ", ".join(t for _h, t in sorted(picks)[:-1]) + ")" if len(picks) > 1 else "")
                                 if picks else "NONE - no type met the mark, so leave non-handicaps alone"))
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    m = nhguide.model(hist_path, base)
    end = f"{date.today().year + 1}-01-01"
    d = ownsp.table(hist_path, base, first="2025-01-01", last=end, hcap=0)
    d["X"] = np.hstack([d["X"], novsp.extras(hist_path, d, end)])
    ours = {(r, h): (p, n) for r, h, p, n in zip(d["race"], d["horse"], novsp.apply(m, d), np.nan_to_num(d["X"][:, BASE.index("n_jumps")]))}
    del d
    parts = []
    for y in (2025, 2026):
        print(f"  our prices are made - now the bookies', {y}", flush=True)
        parts.append(bspguess.load(hist_path, base, y, hcap=0)[0])
    b = {k: np.concatenate([p[k] for p in parts]) for k in ("race", "horse", "course", "bsp", "best", "fair")}
    b["now"] = [x for p in parts for x in p["now"]]
    if len(b["bsp"]) < 200:
        return f"Only {len(b['bsp'])} horses with full night-before prices - not enough."
    db = sqlite3.connect(hist_path, timeout=60)
    q = "SELECT race_id, type, rtype, grade, region FROM races2 WHERE hcap=0 AND date >= ?" + bspguess.NO_HUNTERS
    from .factors import code
    what, ire = {}, Counter()
    for rid, ty, rt, g, reg in db.execute(q, (START,)):
        c = code(str(ty or ""))
        if c in ("H", "C"):
            what[rid] = kind(c, rt, g)
            ire[what[rid]] += reg == "IRE"
    ownsp.opened(hist_path, "--nhtypes")       # on record: GB 2026 has now been seen for every kind of non-handicap
    db.close()
    got = [ours.get(k, (np.nan, np.nan)) for k in zip(b["race"], b["horse"])]
    return report(b, np.array([g[0] for g in got], float), np.array([g[1] == 0 for g in got], bool), np.array([what.get(r, TYPES[6]) for r in b["race"]], object), ire)
