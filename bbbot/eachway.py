"""Harry 27 Dec: 'what about testing each way?'

Rule L's ten a day exactly as they're sent (main bookies' prices, the ten furthest above ours, jumps season): the same £1 a bet, all on the win, or 50p each way at the
terms bookies usually pay in a handicap (placers.terms; no extra places). There are no saved place prices, so each half is measured by what it's WORTH:
  win half    the price taken against Betfair SP, as everywhere else
  place half  what it pays at the price taken x how often horses at that SP in that size of field were placed in 2016-24
That is far steadier than one year's results. What really happened is shown as well, with the longest losing run and the worst drop.

JUDGED, written down before running, on 2025:  EACH WAY IS WORTH MORE than win only, on both halves of the tracks and overall by more than the give or take.
If not, win only makes more, and each way is only a way of buying a smoother ride. The splits underneath are to look at only: a split that looks good here needs its
own go at 2026 (BB_FINAL=1)."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import ownsp, season, steam
from .backed import halves
from .bspguess import value
from .forgotten import careers
from .market2h import give_take
from .placers import terms
from .rank10 import MOST, gather, ten


def place_rates(hist_path: str, base, last: str, bands: int = 25):
    """A function: (SP, field) -> how often horses like that were placed, from 2016 up to `last`."""
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    f.execute("ATTACH DATABASE ? AS h", (f"file:{hist_path}?mode=ro",))
    got = f.execute("SELECT x.bsp, x.field, r.pos, r.nf, x.date FROM features x JOIN h.runs r ON r.race_id=x.race_id AND r.horse_id=x.horse_id"
                    " WHERE x.hcap=1 AND x.code IN ('H','C') AND x.bsp > 1 AND x.field >= 5 AND x.date >= '2016-01-01' AND x.date < ?", (last,)).fetchall()
    f.close()
    got = [r for r in got if not season.only() or season.on(r[4])]
    lb, n = np.log([r[0] for r in got]), np.array([r[1] for r in got], int)
    y = np.array([r[2] is not None and not r[3] and r[2] <= terms(r[1])[0] for r in got], float)
    cut = np.quantile(lb, np.linspace(0, 1, bands + 1)[1:-1])
    cell = lambda b, k: np.clip(k, 5, 18).astype(int) * 100 + np.searchsorted(cut, np.log(b))  # noqa: E731
    u, ix = np.unique(cell(np.exp(lb), n), return_inverse=True)
    rate, seen = np.bincount(ix, y) / np.bincount(ix), np.bincount(ix)

    def at(bsp: np.ndarray, field: np.ndarray) -> np.ndarray:
        c = cell(bsp, field)
        j = np.minimum(np.searchsorted(u, c), len(u) - 1)
        return np.where((u[j] == c) & (seen[j] >= 30), rate[j], np.nan)
    return at


def ride(profit: np.ndarray) -> tuple[int, float]:
    """(longest run of bets without a profit, worst drop from a high point)"""
    run = most = 0
    for p in profit:
        run = 0 if p > 0 else run + 1
        most = max(most, run)
    c = np.concatenate([[0.0], np.cumsum(profit)])
    return most, float((np.maximum.accumulate(c) - c).max())


def report(x: dict, chance: np.ndarray, what: str) -> str:
    """x: the bets in date order, with best (price taken), bsp, field, won, placed, old. chance: how often horses like that are placed."""
    pays = np.array([1 + terms(int(n))[1] * (p - 1) if terms(int(n))[0] else np.nan for n, p in zip(x["field"], x["best"])])
    ok = ~np.isnan(pays) & ~np.isnan(chance)
    x, pays, chance = {k: v[ok] for k, v in x.items()}, pays[ok], chance[ok]
    held, race = halves(x["course"]), x["race"]
    win, place = value(x["best"], x["bsp"]), chance * pays - 1
    ew = (win + place) / 2
    real_w, real_p = np.where(x["won"], x["best"], 0.0) - 1, np.where(x["placed"], pays, 0.0) - 1
    real_e = (real_w + real_p) / 2
    m1 = lambda y, m: f"{y[m].mean():+.1%}"  # noqa: E731

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        d = ew[m] - win[m]
        return (f"  {lab} (n{int(m.sum())}): win only {m1(win, m)} · each way {m1(ew, m)} (place half {m1(place, m)}) · each way is {d.mean():+.1%} (give or take {give_take(d, race[m]):.1%})"
                f" · placed {x['placed'][m].mean():.0%}, expected {chance[m].mean():.0%}")
    all_ = np.ones(len(race), bool)
    n, p = x["field"], x["best"]
    out = [f"RULE L'S {MOST} A DAY, {what}, main bookies' prices, £1 a bet (win, or 50p each way) · left out, under 5 runners: {int((~ok).sum())}",
           row("EVERY BET (judged)", all_), row("  test tracks", ~held), row("  held-back tracks", held), "\nWHAT REALLY HAPPENED"]
    for lab, y in (("win only", real_w), ("each way", real_e)):
        r, drop = ride(y)
        out.append(f"  {lab}: {y.sum():+.0f} points from {len(y)} bets ({y.mean():+.1%}) · a profit on {np.mean(y > 0):.0%} of bets · longest run without one {r} · worst drop {drop:.0f} points")
    out.append("\nTO LOOK AT ONLY")
    for lab, m in (("good old form", x["old"]), ("without it", ~x["old"]), ("5-7 runners, two places at 1/4", n < 8), ("8-11 runners, three at 1/5", (n >= 8) & (n < 12)), ("12-15 runners, three at 1/4", (n >= 12) & (n < 16)),
                   ("16+ runners, four at 1/4", n >= 16), ("8/1 or shorter", p <= 9), ("over 8/1, up to 14/1", (p > 9) & (p <= 15)), ("over 14/1", p > 15)):
        out.append(row(lab, m))
    d = ew - win
    good = all((h.sum() >= 100 and d[h].mean() > 0) for h in (~held, held)) and d.mean() > give_take(d, race)
    out.append("\nJUDGED: " + ("YES - each way is worth more than win only" if good else "NO - win only is worth more" if d.mean() < 0 else "NO - no clear difference"))
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    print("  how often horses get placed, by SP and field size", flush=True)
    at = place_rates(hist_path, base, "2025-01-01")
    db = sqlite3.connect(hist_path, timeout=120)
    runs, field = careers(db, f"{y - 1}-01-01", f"{y + 1}-01-01")
    g = gather(hist_path, base, y, runs, field)
    if len(g["race"]) < 200:
        db.close()
        return "Not enough night-before prices to go on"
    pick = np.flatnonzero(ten(g["day"], g["over"] >= ownsp.EDGE, g["over"]))
    pick = np.array(sorted(pick, key=lambda i: (g["day"][i], g["race"][i])))
    x = {k: g[k][pick] for k in ("race", "course", "day", "best", "bsp", "won", "field")}
    x["old"] = g["X"][pick, 2] == 1
    pos = [db.execute("SELECT pos, nf FROM runs WHERE race_id=? AND horse_id=?", (g["race"][i], g["horse"][i])).fetchone() for i in pick]
    db.close()
    x["placed"] = np.array([bool(r and r[0] is not None and not r[1] and r[0] <= terms(int(n))[0]) for r, n in zip(pos, x["field"])], bool)
    return (ownsp.opened(hist_path, "--eachway") + "\n" if steam.FINAL else "") + report(x, at(x["bsp"], x["field"]), f"{y} season, GB and Ireland")
