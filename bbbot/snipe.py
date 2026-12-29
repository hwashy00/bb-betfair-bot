"""Harry 27 Dec: 'I'm wondering if we can snipe on the exchange some high offers for low stakes' ... 'we'd do our model. Bet anything higher, max £5 per horse'.

Rule L's own price for every jumps handicapper (season, GB and Ireland), against BETFAIR EXCHANGE from 6pm to 10pm the night before instead of the bookies. A bet is
taken the first moment the exchange price, after 2% commission, is above ours; 20/1 or shorter; £5 a horse, once. Worth = that price after commission v Betfair SP.
The saved prices don't say how much money was there, so a price more than 50% above the best bookie is taken to be pennies: left out of what's judged, shown apart.

JUDGED, written down before running, on 2025, 100+ bets on each half of the tracks:
  A. ANYTHING HIGHER THAN OUR PRICE: worth over 0 by more than the give or take on both halves
  B. 25%+ HIGHER, rule L's own bar: the same
2026 opens once (BB_FINAL=1), after a pass. Even then only the live tracker can say whether £5 was really there."""
from __future__ import annotations

import json
import sqlite3
import zlib
from bisect import bisect_right
from datetime import datetime, timedelta

import numpy as np

from . import bspguess, ownlive, ownsp, season, steam
from .backed import halves
from .bspguess import CAP, MAXP, MIN_N, night
from .eachway import ride
from .market2h import give_take
from .rank10 import MOST, ten
from .shorten import COMM, exchange_line

HOURS, ODD, STAKE = 4, 1.5, 5.0


def net(p):
    """What a price really pays after commission."""
    return 1 + (p - 1) * (1 - COMM)


def first_over(line: list, start: datetime, need: float, top: float = MAXP) -> float | None:
    """The first exchange price on offer between `start` and HOURS later that pays `need` or more after commission."""
    k = bisect_right([t for t, _p in line], start) - 1
    seen = ([line[k][1]] if k >= 0 else []) + [p for t, p in line[k + 1:] if t <= start + timedelta(hours=HOURS)]
    return next((p for p in seen if net(p) >= need and p <= top), None)


def gather(hist_path: str, base, year: int) -> dict:
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    offs = dict(f.execute("SELECT race_id, off FROM features WHERE hcap=1 AND date >= ? AND date < ?", (f"{year}-01-01", f"{year + 1}-01-01")))
    f.close()
    hist = sqlite3.connect(hist_path, timeout=60)
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    out: dict = {k: [] for k in ("race", "course", "day", "region", "ours", "bookie", "bsp", "won", "six", "any", "big", "main", "horse")}
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
        ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        print(f"  the bookies' prices, {region} {year}", flush=True)
        b, _w = bspguess.load(hist_path, base, year, region=region)
        print(f"  Betfair's prices the night before, {region} {year}", flush=True)
        for i, k in enumerate(zip(b["race"], b["horse"])):
            o = ours.get(k)
            if not o:
                continue
            got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
            if not got and old:
                got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", k).fetchone()
            line, at = exchange_line(json.loads(zlib.decompress(got[0]))) if got else [], night(datetime.fromisoformat(str(offs[k[0]])))
            j = bisect_right([t for t, _p in line], at) - 1
            row = (k[0], str(b["course"][i]), str(offs[k[0]])[:10], region, o, b["best"][i], b["bsp"][i], b["won"][i], line[j][1] if j >= 0 else np.nan,
                   first_over(line, at, o) or np.nan, first_over(line, at, o * ownsp.EDGE) or np.nan,
                   max((p for n, p in b["now"][i].items() if ownlive._KEY.get(n.lower().replace(" ", "")) and o * ownsp.EDGE <= p <= MAXP), default=np.nan),   # rule L's bet, if it is one
                   k[1])
            for c, v in zip(out, row):
                out[c].append(v)
    raw.close()
    hist.close()
    return {k: np.array(v, object if k in ("race", "course", "day", "region", "horse") else bool if k == "won" else float) for k, v in out.items()}


def report(x: dict, what: str) -> str:
    held, race = halves(x["course"]), x["race"]
    have = ~np.isnan(x["six"])
    out = [f"BETFAIR EXCHANGE THE NIGHT BEFORE, 6pm to 10pm · {what} · {len(race)} runners, {have.mean():.0%} had an exchange price at 6pm",
           f"  at 6pm the exchange, after commission, was better than the best bookie on {np.mean(net(x['six'][have]) > x['bookie'][have]):.0%} of them, and 50%+ better on {np.mean(x['six'][have] > ODD * x['bookie'][have]):.0%}"]

    def row(lab, p, m):
        m = m & ~np.isnan(p)
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        v = np.minimum(net(p) / x["bsp"], CAP) - 1
        h = lambda q: f"{v[q].mean():+.1%} (give or take {give_take(v[q], race[q]):.1%})" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab} (n{int(m.sum())}): worth v SP {h(m)} · test {h(m & ~held)} · held-back {h(m & held)}\n     went off shorter {(x['bsp'][m] < net(p[m])).mean():.0%}"
                f" · middle price {np.median(p[m]):.1f}, SP {np.median(x['bsp'][m]):.1f} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.1f} expected")

    def money(lab, p, m):
        ix = np.array(sorted(np.flatnonzero(m & ~np.isnan(p)), key=lambda i: (x["day"][i], race[i])), int)
        if len(ix) < 30:
            return f"  {lab}: too few"
        y = STAKE * np.where(x["won"][ix], (p[ix] - 1) * (1 - COMM), -1.0)
        w = STAKE * (np.minimum(net(p[ix]) / x["bsp"][ix], CAP) - 1).sum()
        r, drop = ride(y)
        n = len(set(x["day"][ix]))
        return f"  {lab}: {len(ix) / n:.0f} a day on {n} days · staked £{STAKE * len(ix):,.0f} · really made £{y.sum():+,.0f}, SP says £{w:+,.0f} · worst drop £{drop:,.0f} · longest losing run {r}"
    sane = lambda p: ~(p > ODD * x["bookie"])  # noqa: E731
    A, B = x["any"], x["big"]
    all_ = np.ones(len(race), bool)
    edge = lambda p: np.nan_to_num(net(p) / x["ours"], nan=0.0)  # noqa: E731
    top = ten(x["day"], ~np.isnan(B) & sane(B), edge(B), MOST)
    L = np.where((x["bookie"] >= ownsp.EDGE * x["ours"]) & (x["bookie"] <= MAXP), x["bookie"], np.nan)
    out += ["\nJUDGED", row("A. ANYTHING HIGHER than our price", A, sane(A)), row("B. 25%+ HIGHER than our price", B, sane(B)),
            "\nIN MONEY, £5 a horse", money("A. anything higher", A, sane(A)), money("B. 25%+ higher", B, sane(B)), money(f"B, {MOST} a day at most", B, top),
            "\nTO LOOK AT ONLY"]
    g = edge(A)
    for lab, lo, hi in (("up to 10% higher", 1.0, 1.1), ("10-25% higher", 1.1, 1.25), ("25-50% higher", 1.25, 1.5), ("50%+ higher", 1.5, 99)):
        out.append(row(lab, A, sane(A) & (g >= lo) & (g < hi)))
    out += [row("50%+ above the best bookie as well (pennies? left out above)", A, ~sane(A)), row("B in GB", B, sane(B) & (x["region"] == "GB")), row("B in Ireland", B, sane(B) & (x["region"] == "IRE"))]
    both = ~np.isnan(B) & sane(B) & ~np.isnan(L)
    out += [row("B, when a bookie was 25%+ too big too", B, both), row("B, when no bookie was", B, sane(B) & np.isnan(L)),
            f"  bets rule L had at the bookies: {int((~np.isnan(L)).sum())}, and the exchange had {both.sum() / max((~np.isnan(L)).sum(), 1):.0%} of them 25%+ too big"]
    say = []
    for p in (A, B):
        m, v = ~np.isnan(p) & sane(p) & all_, np.minimum(net(p) / x["bsp"], CAP) - 1
        hs = [m & ~held, m & held]
        say.append("TOO FEW" if min(h.sum() for h in hs) < MIN_N else "PASSED" if all(v[h].mean() > give_take(v[h], race[h]) for h in hs) else "FAILED")
    out.append(f"\nJUDGED:\n  A. anything higher than our price: {say[0]}\n  B. 25%+ higher: {say[1]}")
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    x = gather(hist_path, base, y)
    if len(x["race"]) < 200 or np.isnan(x["six"]).all():
        return "Not enough exchange prices the night before to go on"
    return (ownsp.opened(hist_path, "--snipe") + "\n" if steam.FINAL else "") + report(x, f"{y}{' season' if season.only() else ''}, GB and Ireland")
