"""Harry 27 Dec: never back a last-time-out winner - but 'the rule is different for unexposed types'. Unexposed = five or fewer hurdle runs.

`rules --lto` (20 Dec) looked at all last-time winners together: only 1-3% worse than their price says. This is the split it never made.
Handicap hurdles in GB and Ireland, jumps season, 2016-24, Betfair SP 20/1 or shorter. Horses that won their last jumps race are set against horses at the SAME
price, equally exposed, that didn't: do they win as often? -5% = 5% fewer wins than those did. Hurdle runs are counted from 2014 on. 2025 and 2026 stay shut for this split.

JUDGED, written down before running, 300+ last-time winners on each half of the tracks for both sorts. He's RIGHT if both hold:
  1. EXPOSED last-time winners win less than the others at their price on both halves, and by more than the give or take overall
  2. UNEXPOSED ones don't (not worse by more than the give or take overall)"""
from __future__ import annotations

import sqlite3

import numpy as np

from . import season
from .backed import halves
from .bspguess import MAXP

FIRST, LAST, FEW, ENOUGH, BANDS = "2016-01-01", "2025-01-01", 5, 300, 20


def load(hist_path: str, base) -> dict:
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    got = f.execute("SELECT race_id, course, date, code, bsp, won, lto_won, n_code, days_off, cls FROM features WHERE hcap=1 AND code IN ('H','C') AND date >= ? AND date < ?"
                    " AND bsp > 1 AND bsp <= ? AND pos1 IS NOT NULL", (FIRST, LAST, MAXP)).fetchall()
    f.close()
    db = sqlite3.connect(hist_path, timeout=60)
    reg = dict(db.execute("SELECT race_id, region FROM races2 WHERE date >= ? AND date < ?", (FIRST, LAST)))
    db.close()
    rows = [(r, str(c), str(d)[:10], k == "H", b, w == 1, lw == 1, n or 0, off or 0, cls or 0, reg.get(r)) for r, c, d, k, b, w, lw, n, off, cls in got
            if reg.get(r) in ("GB", "IRE") and not (season.only() and not season.on(d))]
    names = ("race", "course", "day", "hurdle", "bsp", "won", "lto", "runs", "off", "cls", "region")
    kinds = dict(hurdle=bool, won=bool, lto=bool, bsp=float, runs=float, off=float, cls=float)
    return {k: np.array(v, kinds.get(k, object)) for k, v in zip(names, zip(*rows))} if rows else {}


def expected(bsp: np.ndarray, won: np.ndarray, other: np.ndarray) -> np.ndarray:
    """The chance a horse at this price has, going by how the `other` horses at about the same price did."""
    lb = np.log(bsp)
    b = np.searchsorted(np.quantile(lb[other], np.linspace(0, 1, BANDS + 1)[1:-1]), lb)
    w, e = np.bincount(b[other], won[other], BANDS), np.bincount(b[other], 1 / bsp[other], BANDS)
    return (w / np.maximum(e, 1e-9))[b] / bsp


def short(x: dict, e: np.ndarray, m: np.ndarray) -> tuple[float, float]:
    """(wins against expected, give or take = two standard errors with a race as one piece of evidence)."""
    _u, i = np.unique(x["race"][m].astype(str), return_inverse=True)
    d, tot = np.bincount(i, x["won"][m] - e[m]), e[m].sum()
    return float(d.sum() / tot), float(2 * np.sqrt((d ** 2).sum()) / tot)


def report(x: dict) -> str:
    held = halves(x["course"])
    out = [f"LAST-TIME WINNERS, EXPOSED AND UNEXPOSED · handicap hurdles, GB and Ireland, jumps season 2016-24, SP 20/1 or shorter · {int(x['hurdle'].sum())} runners",
           "  each % is how many more or fewer winners than horses at the same price, equally exposed, that didn't win last time"]
    new = x["runs"] <= FEW
    e = np.full(len(new), np.nan)
    for hd in (True, False):
        for g in (new, ~new):
            s = g & (x["hurdle"] == hd)
            if (s & ~x["lto"]).sum() >= 10 * BANDS:
                e[s] = expected(x["bsp"][s], x["won"][s], ~x["lto"][s])
    ok = ~np.isnan(e)
    H = x["hurdle"] & x["lto"] & ok

    def row(lab, m):
        if m.sum() < 100:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        back = np.where(x["won"][m], (x["bsp"][m] - 1) * 0.98, -1.0).mean()
        return f"  {lab} (n{int(m.sum())}): {a:+.1%} (give or take {g:.1%}) · {int(x['won'][m].sum())} won v {e[m].sum():.0f} · every one backed at SP {back:+.1%}"
    out.append("\nJUDGED")
    got = {}
    for lab, g in (("EXPOSED, more than five hurdle runs", ~new), ("UNEXPOSED, five or fewer", new)):
        m = H & g
        n = [int((m & h).sum()) for h in (~held, held)]
        got[lab[0]] = None if min(n) < ENOUGH else [short(x, e, m), short(x, e, m & ~held), short(x, e, m & held)]
        out += [row(lab, m), "   " + row("test tracks", m & ~held), "   " + row("held-back tracks", m & held)]
    other = x["hurdle"] & ~x["lto"] & ok
    out += ["  the horses they're set against:", "   " + row("exposed, didn't win last time", other & ~new), "   " + row("unexposed, didn't win last time", other & new)]
    E, U = got["E"], got["U"]
    if E and U:
        gt = float(np.hypot(E[0][1], U[0][1]))
        d = U[0][0] - E[0][0]
        out.append(f"  unexposed better than exposed by {d:+.1%} (give or take {gt:.1%}): {'more' if d > gt else 'NOT more'} than luck could do")
    out.append("\nTO LOOK AT ONLY (last-time winners)")
    for a, b in ((0, 2), (3, 5), (6, 9), (10, 15), (16, 999)):
        out.append(row(f"{a}-{b} hurdle runs" if b < 999 else f"{a}+ hurdle runs", H & (x["runs"] >= a) & (x["runs"] <= b)))
    for g, w in ((~new, "exposed"), (new, "unexposed")):
        out += [row(f"{w}, SP under 5/1", H & g & (x["bsp"] < 6)), row(f"{w}, 5/1 to 20/1", H & g & (x["bsp"] >= 6)),
                row(f"{w}, won in the last 3 weeks", H & g & (x["off"] <= 21)), row(f"{w}, longer ago", H & g & (x["off"] > 21)),
                row(f"{w}, GB", H & g & (x["region"] == "GB")), row(f"{w}, Ireland", H & g & (x["region"] == "IRE")),
                row(f"{w}, CHASES (by chase runs)", ~x["hurdle"] & x["lto"] & ok & g)]
        out.append(f"  {w} by year: " + " · ".join(f"{y} {short(x, e, m)[0]:+.0%}" for y in sorted({d[:4] for d in x["day"]}) if (m := H & g & np.array([d[:4] == y for d in x["day"]], bool)).sum() >= 50))
    out.append("\nJUDGED:")
    if not E or not U:
        return "\n".join(out + [f"  TOO FEW TO JUDGE ({ENOUGH} needed on each half)"])
    one = E[1][0] < 0 and E[2][0] < 0 and E[0][0] < -E[0][1]
    two = U[0][0] >= -U[0][1]
    out += [f"  1. exposed last-time winners do worse than their price: {'YES' if one else 'NO'}", f"  2. unexposed ones don't: {'YES' if two else 'NO, they do too'}",
            f"  HARRY'S RULE: {'RIGHT' if one and two else 'NOT SHOWN'}"]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    x = load(hist_path, base)
    return report(x) if x else "No runners found."
