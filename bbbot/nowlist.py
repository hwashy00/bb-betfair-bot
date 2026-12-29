"""Harry 29 Dec: 'what about class 4/5 linked with !' - the two things that have each passed their own 2026 check, put together, which is how the evening list
now picks: GB Class 4 and 5 only (Ireland as it is), and nothing Betfair has 25%+ too big as well (the ⚠️).

Rule L at the main bookies, 6pm the night before, jumps season, both years. TO LOOK AT ONLY: 2025 and 2026 have both been opened for each of the two on its own,
so this proves nothing new. It says what the list as it now runs did in the test, and whether each filter still does anything once the other is on."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import ownsp
from .bspguess import CAP
from .classmark import LOW
from .market2h import give_take
from .snipe import gather, net

YEARS = (2025, 2026)


def classes(base) -> dict:
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    out = dict(f.execute("SELECT race_id, MAX(cls) FROM features WHERE date >= ? GROUP BY race_id", (f"{YEARS[0]}-01-01",)))
    f.close()
    return out


def report(x: dict) -> str:
    bet = ~np.isnan(x["main"])
    x = {k: v[bet] for k, v in x.items()}
    v, race, day = np.minimum(x["main"] / x["bsp"], CAP) - 1, x["race"], x["day"].astype(str)
    ex = net(x["six"])
    red = np.nan_to_num(ex, nan=0.0) >= ownsp.EDGE * x["ours"]
    gb, ire = x["region"] == "GB", x["region"] == "IRE"
    c = np.nan_to_num(x["cls"], nan=0.0)
    low, high = gb & np.isin(c, LOW), gb & (c >= 1) & ~np.isin(c, LOW)
    listed = (low | ire) & ~red                                        # tonight's rule; a GB race with no class on file would stay in too, there are none in the test

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f}")
    out = ["TO LOOK AT ONLY: both years have been opened for each filter on its own", "",
           "CLASS 4-5 AND NO ⚠️ TOGETHER · rule L at the main bookies, 6pm the night before, jumps season"]
    for y in YEARS:
        m = np.char.startswith(day, str(y))
        if not m.any():
            continue
        out += [f"\n{y}", row("every rule L bet", m), row("THE LIST AS IT NOW RUNS (GB Class 4-5 + Ireland, no ⚠️)", m & listed), row("everything it leaves out", m & ~listed),
                "  GB, the four corners:", "  " + row("Class 4-5, clear", m & low & ~red), "  " + row("Class 4-5, ⚠️", m & low & red),
                "  " + row("Class 1-3, clear", m & high & ~red), "  " + row("Class 1-3, ⚠️", m & high & red),
                "  Ireland:", "  " + row("clear", m & ire & ~red), "  " + row("⚠️", m & ire & red)]
        days = sorted(set(day[m]))
        n = np.array([int((listed & (day == d)).sum()) for d in days])
        out.append(f"  bets a day on the list: {n.mean():.1f} · none on {np.mean(n == 0):.0%} of racing days · more than 10 on {np.mean(n > 10):.0%}")
    out.append("\nTHE LIST AS IT NOW RUNS, by spell")
    for lab, a, z in (("spring 2025 (17 March to April)", "2025-01-01", "2025-05-01"), ("autumn 2025", "2025-09-01", "2026-01-01"), ("early 2026 (to April)", "2026-01-01", "2026-05-01"),
                      ("autumn 2026 (to 11 December)", "2026-09-01", "2027-01-01"), ("December 2025", "2025-12-01", "2026-01-01"), ("December 2026 (to the 11th)", "2026-12-01", "2027-01-01")):
        out.append(row(lab, listed & (day >= a) & (day < z)))
    return "\n".join(out)


def collect(hist_path: str, base) -> dict | None:
    """Both years' runners with the class of each race."""
    cls, parts = classes(base), []
    for y in YEARS:
        x = gather(hist_path, base, y)
        if len(x["race"]):
            x["cls"] = np.array([cls.get(r) or np.nan for r in x["race"]], float)
            parts.append(x)
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]} if parts else None


def run(hist_path: str, base) -> str:
    x = collect(hist_path, base)
    return report(x) if x else "No night-before prices found."
