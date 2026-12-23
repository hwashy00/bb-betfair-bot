"""Harry 23 Dec, 'out of interest': the scrapped core angle at 6pm night-before bookie prices in 2026, on the same yardstick as our
own SP model (best bookie price against Betfair SP). NOT a clean test: the angle was found and tuned on data that included 2026.

The angle as it last ran: handicap over jumps, Class 4 or below, mark within 3lb of (or below) its last winning mark, 2+ poor runs in
its last 3, and conditions it handles. GB only here."""
from __future__ import annotations

import hashlib
import sqlite3

import numpy as np

from .bspguess import MAXP, load, value
from .factors import factors_for
from .market2h import give_take
from .tissue import _prev_runs

CORE = "CORE: on win mark, poor lately, conditions ok"
FIELDS = ("race_id", "horse_id", "horse", "date", "course", "type", "hcap", "going", "dist", "region", "field", "rating", "wt", "age", "headgear",
          "trainer_id", "jockey_id", "wmax", "wmin", "cls", "rtype", "claim", "draw")
SQL = ("SELECT ru.race_id, ru.horse_id, ru.horse, ra.date, ra.course, ra.type, ra.hcap, ra.going, ra.dist, ra.region, ra.field, ru.rating, ru.wt,"
       " ru.age, ru.headgear, ru.trainer_id, ru.jockey_id, ra.wmax, ra.wmin, ra.cls, ra.rtype, ru.claim, ru.draw FROM runs ru JOIN races2 ra"
       " USING(race_id) WHERE ru.race_id=? AND ru.horse_id=?")


def is_core(db, rid: str, hid: str) -> tuple[bool, bool]:
    """(fits the angle, in Class 4 or below)"""
    row = db.execute(SQL, (rid, hid)).fetchone()
    if not row:
        return False, False
    t = dict(zip(FIELDS, row))
    f = factors_for(db, t, _prev_runs(db, hid, t["date"]))
    return f.get(CORE) == "yes", f.get("CORE yes × class") not in ("Class 3", "Class 1-2")


def report(b: dict, core: np.ndarray, low: np.ndarray) -> str:
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in b["course"]], bool)
    best, bsp, ok = b["best"], b["bsp"], b["best"] <= MAXP
    v = value(best, bsp)

    def row(lab, m):
        def half(q):
            return f"{v[q].mean():+.1%} (give or take {give_take(v[q], b['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"
        s = f"  {lab}\n     worth: test {half(m & ~held)} · held-back {half(m & held)}"
        if m.any():
            s += (f"\n     went off shorter than you took {(bsp[m] < best[m]).mean():.0%} · middle price {np.median(best[m]):.1f} -> SP {np.median(bsp[m]):.1f} · "
                  f"{int(b['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected from SP · actual profit {np.where(b['won'][m], best[m] - 1, -1).mean():+.1%}")
        return s
    return "\n".join([
        "THE OLD CORE ANGLE IN 2026, out of interest - GB jumps handicaps, best bookie price at 6pm the night before, 20/1 or shorter · 'worth' = "
        "that price against Betfair SP (over 0 = a good bet)",
        "  Not a clean test: the angle was found on data that included 2026. Our own SP model scored +20.9% / +20.1% on this.", "",
        row("EVERY HORSE", ok), row("CORE ANGLE (Class 4 and below, as it ran)", ok & core & low), row("core angle in Class 1-3 (it left these out)", ok & core & ~low),
        "\nFINISHED"])


def run(hist_path: str, base) -> str:
    b, _why = load(hist_path, base, 2026)
    db = sqlite3.connect(hist_path, timeout=120)
    got = []
    for i, (r, h, p) in enumerate(zip(b["race"], b["horse"], b["best"]), 1):
        got.append(is_core(db, r, h) if p <= MAXP else (False, False))
        if i % 1000 == 0:
            print(f"  checked {i}/{len(b['race'])}", flush=True)
    db.close()
    g = np.array(got, bool).reshape(-1, 2)
    return report(b, g[:, 0], g[:, 1])
