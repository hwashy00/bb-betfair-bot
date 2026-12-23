"""Harry 23 Dec, from Exiguus (Market Rasen, 26 Dec 2026): 'first run back off a break, should get fitter; was 100/1 so not
fancied'. Get on BEFORE the improved run: does the money come for these from 2 hours out?

THE RULE, written down before running:
  - GB handicap hurdle, Class 4 and below
  - last run (any code) was over jumps or in a bumper, and was its first after 60+ days off
  - it finished 4th or worse, or didn't finish, at SP 33/1 or bigger
  - back within 60 days
  - 30/1 or shorter on Betfair 2 hours before the off (Harry: back up to 30/1 hoping for low 20s)
Beside it: the same big price last time but NOT off a break (does fitness matter?) and second run back but under 33/1 last
time (does being unfancied matter?).

JUDGED, needs all of these on BOTH halves of the tracks: worth over 0 against SP after commission; better than the market
signals (market2h) already expected; better than both comparison groups. At least 50 horses on each half.
March-December 2025; 2026 locked."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import date

import numpy as np

from .factors import code
from .market2h import give_take, load, rate
from .shorten import COMM, worth

CAP = 31.0       # 30/1
BIG = 34.0       # 33/1
BREAK = 60
MIN_N = 50
RULE, NOBREAK, FANCIED = "THE RULE", "33/1+ last time, NOT off a break", "second run back, UNDER 33/1 last time"


def group(runs: list, today: str) -> str | None:
    """runs = the horse's runs [(date, type, pos, SP)] in any order; only those before today are used."""
    prev = sorted((x for x in runs if str(x[0])[:10] < today), key=lambda x: str(x[0]), reverse=True)
    if len(prev) < 2:
        return None
    (d1, typ, pos, sp), (d2, *_r) = prev[0], prev[1]
    if code(str(typ or "")) not in ("H", "C", "B") or not sp or sp <= 1 or (pos is not None and pos <= 3):
        return None
    d0, d1, d2 = (date.fromisoformat(str(x)[:10]).toordinal() for x in (today, d1, d2))
    if d0 - d1 > BREAK:
        return None
    back = d1 - d2 >= BREAK
    return RULE if back and sp >= BIG else NOBREAK if sp >= BIG else FANCIED if back else None


def report(d: dict, g: np.ndarray, why: dict) -> str:
    n = len(d["bsp"])
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if n < 200 or min(held.sum(), (~held).sum()) < 100:
        return f"Only {n} horses with full prices - not enough."
    w = worth(d["ex"], d["bsp"])
    pl = np.where(d["won"], (d["ex"] - 1) * (1 - COMM), -1.0)
    pred, _c = rate(d["X"], w, held)   # what the market signals expected, learnt on the other half of the tracks
    extra = w - pred
    low = d["cls"] >= 8

    def half(x, q):
        return f"{x[q].mean():+.1%} (give or take {give_take(x[q], d['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 15 else f"too few (n{int(q.sum())})"

    def row(lab, m, full=True):
        s = f"  {lab}\n     worth: test {half(w, m & ~held)} · held-back {half(w, m & held)}"
        if full and m.sum() >= 15:
            s += (f"\n     better than the market signals expected by: test {half(extra, m & ~held)} · held-back {half(extra, m & held)}"
                  f"\n     shortened {(d['bsp'][m] < d['ex'][m]).mean():.0%} · middle price {np.median(d['ex'][m]):.1f} -> SP "
                  f"{np.median(d['bsp'][m]):.1f} · {int(d['won'][m].sum())} won v {(1 / d['bsp'][m]).sum():.1f} expected · actual profit {pl[m].mean():+.1%}")
        return s
    A, B, C = (low & (g == x) for x in (RULE, NOBREAK, FANCIED))
    out = ["NOT FANCIED ON ITS FIRST RUN BACK, FITTER TODAY? - GB handicap hurdles, Class 4 and below, 30/1 or shorter 2 hours out · "
           "'worth' = the 2-hour Betfair price against SP, after commission (over 0 = a good bet)",
           f"  {int(low.sum())} horses in {len(set(d['race'][low]))} races · left out (all classes): "
           + ", ".join(f"{v} races {k}" for k, v in why.items()), "",
           row("EVERY HORSE", low), "",
           row("THE RULE (judged): last run was its first after 60+ days off, unplaced at 33/1+, back within 60 days", A), "",
           "TO COMPARE:", row(NOBREAK, B), row(FANCIED, C), "", "THE RULE, split (not judged, small numbers):"]
    out += [row(lab, A & m, False) for lab, m in (("first ever handicap", d["n_hcap"] == 0), ("been in handicaps before", d["n_hcap"] > 0),
                                                  ("20/1 or shorter at 2 hours", d["ex"] <= 21), ("20/1 to 30/1 at 2 hours", d["ex"] > 21))]
    out.append("\nJUDGED:")
    sides = (("test", ~held), ("held-back", held))
    if min((A & h).sum() for _s, h in sides) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({int((A & ~held).sum())} test, {int((A & held).sum())} held-back; needs {MIN_N} on each)")
        return "\n".join(out)
    ok = True
    for lab, f in (("worth over 0", lambda h: w[A & h].mean() > 0),
                   ("better than the market signals expected", lambda h: extra[A & h].mean() > 0),
                   ("better than the same price last time, no break", lambda h: (B & h).any() and w[A & h].mean() > w[B & h].mean()),
                   ("better than second run back at a shorter price", lambda h: (C & h).any() and w[A & h].mean() > w[C & h].mean())):
        res = [bool(f(h)) for _s, h in sides]
        ok &= all(res)
        out.append(f"  {lab}: " + " · ".join(f"{s} {'yes' if x else 'NO'}" for (s, _h), x in zip(sides, res)))
    out.append("  " + ("PASSED" if ok else "FAILED"))
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    d, why = load(hist_path, base, CAP)
    db = sqlite3.connect(hist_path, timeout=60)
    g = np.empty(len(d["bsp"]), object)
    seen: dict = {}
    for i, (h, day) in enumerate(zip(d["horse_id"], d["date"])):
        if h not in seen:
            seen[h] = db.execute("SELECT ra.date, ra.type, ru.pos, ru.sp FROM runs ru JOIN races2 ra USING(race_id)"
                                 " WHERE ru.horse_id=?", (h,)).fetchall()
        g[i] = group(seen[h], day)
    db.close()
    return report(d, g, why)
