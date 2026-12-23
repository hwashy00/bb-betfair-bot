"""Harry 23 Dec: 'what about backing the ones that get backed from 2 hours to 30 min out?'

Rule A watched 60 -> 30 minutes on last TRADED prices. This is the longer window, on the Betfair price really on offer.

THE RULE, written down before running: GB handicap hurdle, 20%+ shorter at 30 minutes than at 2 hours, 20/1 or shorter at
30 minutes, bet at the 30-MINUTE price (after the move: the 2-hour price has gone by then).
JUDGED, needs both on BOTH halves of the tracks, 100+ bets on each: worth over 0 against SP after commission, and better than
horses at the same price that hadn't been backed (less than 10% shorter). Races with a late non-runner are binned.
March-December 2025. 2026 has already been opened for steamers, so only the live paper test could confirm a pass."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from datetime import datetime, timedelta

import numpy as np

from .market2h import GRADES, MIN_BOOK, give_take
from .shorten import COMM, exchange_line, worth
from .tenam import START

MINS = (120, 60, 30)
CUT, QUIET, CAP, MIN_N = 0.20, 0.10, 21.0, 100
BANDS = (3.0, 5.0, 7.0, 10.0, 14.0)


def at(line: list, off: datetime) -> list:
    """Betfair's price on offer 2 hours, 1 hour and 30 minutes out (0 = none yet)."""
    return [next((p for t, p in reversed(line) if t <= off - timedelta(minutes=m)), 0.0) for m in MINS]


def build(races: dict) -> tuple[dict, dict]:
    """{race: [(course, class, field, bsp, won, [2h, 1h, 30min])]} -> (arrays, races left out)."""
    why, keep = {"not every horse priced": 0, "late non-runner": 0}, []
    for rid, rs in races.items():
        if len(rs) < 2 or len(rs) != rs[0][2] or any(min(r[5]) <= 1 for r in rs):
            why["not every horse priced"] += 1
        elif min(sum(1 / r[5][k] for r in rs) for k in range(3)) < MIN_BOOK:
            why["late non-runner"] += 1
        else:
            keep += [(rid, *r[:2], *r[3:5], *r[5]) for r in rs if r[3] and r[3] > 1 and r[5][2] <= CAP]
    cols = ("race", "course", "cls", "bsp", "won", "p120", "p60", "p30")
    return {c: np.array([r[k] for r in keep], object if k < 2 else float) for k, c in enumerate(cols)}, why


def load(hist_path: str, base) -> tuple[dict, dict]:
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = con.execute("SELECT race_id, horse_id, off, course, field, bsp, won, cls FROM features WHERE code='H' AND hcap=1"
                       " AND date >= ? AND date < '2026-01-01'", (START,)).fetchall()
    con.close()
    hist = sqlite3.connect(hist_path, timeout=60)
    gb = {r for r, in hist.execute("SELECT race_id FROM races2 WHERE region='GB' AND date >= ?", (START,))}
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    rows = [r for r in rows if r[0] in gb]
    races: dict = {}
    for i, (rid, hid, off, course, field, bsp, won, cls) in enumerate(rows, 1):
        if i % 2000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        if not got and old:
            got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        try:
            t = datetime.fromisoformat(str(off))
        except ValueError:
            t = None
        p = at(exchange_line(json.loads(zlib.decompress(got[0]))), t) if got and t and t.tzinfo else [0.0] * 3
        races.setdefault(rid, []).append((str(course), cls or 0, field, bsp, int(won == 1), p))
    raw.close()
    hist.close()
    return build(races)


def report(d: dict, why: dict) -> str:
    n = len(d["bsp"])
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if n < 200 or min(held.sum(), (~held).sum()) < 100:
        return f"Only {n} horses with full prices - not enough."
    p, bsp, won = d["p30"], d["bsp"], d["won"] == 1
    w = worth(p, bsp)
    pl = np.where(won, (p - 1) * (1 - COMM), -1.0)
    fall = 1 - p / d["p120"]
    eps = 1e-9
    A, Q = fall >= CUT - eps, fall < QUIET - eps
    band = np.searchsorted(BANDS, p, side="right")

    def like(m, h):
        """What un-backed horses were worth on the same tracks at the same mix of prices."""
        num = den = 0.0
        for b in np.unique(band[m & h]):
            c = Q & h & (band == b)
            if c.any():
                k = (m & h & (band == b)).sum()
                num, den = num + k * w[c].mean(), den + k
        return num / den if den else np.nan

    def half(q):
        return f"{w[q].mean():+.1%} (give or take {give_take(w[q], d['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"

    def row(lab, m, full=False):
        s = f"  {lab}\n     worth: test {half(m & ~held)} · held-back {half(m & held)}"
        if full and m.any():
            s += (f"\n     kept shortening to SP {(bsp[m] < p[m]).mean():.0%} · middle price: 2 hours {np.median(d['p120'][m]):.1f} -> 30 min "
                  f"{np.median(p[m]):.1f} -> SP {np.median(bsp[m]):.1f}\n     {int(won[m].sum())} won v {(1 / bsp[m]).sum():.1f} expected from SP · "
                  f"actual profit {pl[m].mean():+.1%}")
        return s
    out = ["BACKED FROM 2 HOURS TO 30 MINUTES - GB handicap hurdles, 20/1 or shorter at 30 minutes, bet at the 30-MINUTE Betfair price · "
           f"'worth' = that price against SP, after commission (over 0 = a good bet; just taking SP is worth {worth(bsp, bsp).mean():+.1%})",
           f"  {n} horses in {len(set(d['race']))} races · left out: " + ", ".join(f"{v} races {k}" for k, v in why.items()), "",
           row("EVERY HORSE", np.ones(n, bool), True), "", row("THE RULE (judged): 20%+ shorter than at 2 hours", A, True)]
    if A.any():
        out.append(f"     un-backed horses at the same prices: test {like(A, ~held):+.1%} · held-back {like(A, held):+.1%}")
    out += ["", "TO COMPARE:", row("10-20% shorter", (fall >= QUIET - eps) & ~A), row("not backed (less than 10% shorter, or bigger)", Q), "",
            "THE RULE, split (not judged):"]
    out += [row(lab.capitalize(), A & (d["cls"] >= lo) & (d["cls"] <= hi)) for lab, lo, hi in GRADES]
    late = 1 - p / d["p60"] >= 0.10 - eps
    out += [row("money still coming from 1 hour to 30 min (10%+)", A & late), row("money had mostly come by 1 hour", A & ~late),
            row("30%+ shorter than at 2 hours", fall >= 0.30 - eps)]
    out.append("\nJUDGED:")
    sides = (("test", ~held), ("held-back", held))
    ns = [int((A & h).sum()) for _s, h in sides]
    if min(ns) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({ns[0]} test, {ns[1]} held-back; needs {MIN_N} on each)")
        return "\n".join(out)
    ok = True
    for lab, f in (("worth over 0", lambda h: w[A & h].mean() > 0),
                   ("better than un-backed horses at the same prices", lambda h: w[A & h].mean() > like(A, h))):
        res = [bool(f(h)) for _s, h in sides]
        ok &= all(res)
        out.append(f"  {lab}: " + " · ".join(f"{s} {'yes' if x else 'NO'}" for (s, _h), x in zip(sides, res)))
    out.append("  " + ("PASSED" if ok else "FAILED"))
    return "\n".join(out)
