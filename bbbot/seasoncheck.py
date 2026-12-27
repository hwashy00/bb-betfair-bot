"""Harry 27 Dec: 'every test on jumps should be end of september to may' and '10 bets a day is perfect for me'.

Rule L as it runs live, on the two years it has already been tried on, so this is a look, not a test: nothing is judged and nothing is opened.
  1. its bets in the jumps season (season.py) against the summer
  2. how many a day that makes, GB and Ireland together, and how the ten furthest above our price do against the ones left out on the big days"""
from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import date, timedelta

import numpy as np

from . import bspguess, ownlive, ownsp, season
from .backed import halves
from .bspguess import MAXP, value
from .market2h import give_take
from .tenam import START

MOST = 10


def bets(hist_path: str, base, region: str, year: int, days: dict) -> dict:
    d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
    at = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
    print(f"  the bookies' prices, {region} {year}", flush=True)
    b, _w = bspguess.load(hist_path, base, year, region=region, summer=True)
    sp = np.array([at.get(k, np.nan) for k in zip(b["race"], b["horse"])], float)
    m = (b["best"] <= MAXP) & (b["best"] >= ownsp.EDGE * np.nan_to_num(sp, nan=1e9))
    out = {k: b[k][m] for k in ("race", "course", "best", "bsp", "won")}
    return out | dict(over=(b["best"] / sp)[m], day=np.array([days.get(r, "") for r in out["race"]], object), region=np.array([region] * int(m.sum()), object))


def row(lab: str, x: dict, m: np.ndarray) -> str:
    if m.sum() < 30:
        return f"  {lab}: too few (n{int(m.sum())})"
    v, held = value(x["best"], x["bsp"]), halves(x["course"])
    h = lambda q: f"{v[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
    return (f"  {lab}: worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], x['race'][m]):.1%}, n{int(m.sum())}) · test {h(m & ~held)} · held-back {h(m & held)}"
            f" · went off shorter {(x['bsp'][m] < x['best'][m]).mean():.0%} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.1f} expected")


def topped(x: dict, most: int = MOST) -> np.ndarray:
    """The `most` furthest above our price each day."""
    n, out = Counter(), np.zeros(len(x["day"]), bool)
    for i in np.argsort(-x["over"], kind="stable"):
        n[x["day"][i]] += 1
        out[i] = n[x["day"][i]] <= most
    return out


def report(x: dict, last: str) -> str:
    inn, yr = np.array([season.on(d) for d in x["day"]], bool), np.array([str(d)[:4] for d in x["day"]])
    out = []
    for region, name in (("GB", "GB"), ("IRE", "IRELAND")):
        r = x["region"] == region
        out.append(f"{name} - rule L's bets, 20/1 or shorter")
        for y in sorted(set(yr[r])):
            out += [row(f"{y} season", x, r & (yr == y) & inn), row(f"{y} summer", x, r & (yr == y) & ~inn)]
        out += [row("both years, season", x, r & inn), row("both years, summer", x, r & ~inn), ""]
    a, z = date.fromisoformat(START[:10]), date.fromisoformat(last)
    all_ = [(a + timedelta(days=k)).isoformat() for k in range((z - a).days + 1)]
    n = Counter(x["day"])
    out.append("HOW MANY A DAY, GB and Ireland together")
    for lab, ds in (("season", [d for d in all_ if season.on(d)]), ("summer", [d for d in all_ if not season.on(d)])):
        if ds:
            c = np.array([n[d] for d in ds])
            out.append(f"  {lab}: {c.mean():.1f} a day · none on {np.mean(c == 0):.0%} of days · more than {MOST} on {np.mean(c > MOST):.0%} · most {c.max()}"
                       f" · {np.minimum(c, MOST).mean():.1f} a day with {MOST} at most")
    top, big = topped(x), np.array([n[d] > MOST for d in x["day"]], bool)
    out += [f"\nTHE {MOST} FURTHEST ABOVE OUR PRICE, season only", row(f"everything kept with {MOST} at most", x, inn & top), row(f"on the big days: the {MOST} kept", x, inn & big & top),
            row("on the big days: the ones left out", x, inn & big & ~top)]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    db = sqlite3.connect(hist_path, timeout=120)
    days = {r: str(d)[:10] for r, d in db.execute("SELECT race_id, date FROM races2 WHERE date >= '2025-01-01'")}
    db.close()
    parts = [bets(hist_path, base, region, y, days) for region in ("GB", "IRE") for y in (2025, 2026)]
    x = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    return "TO LOOK AT ONLY: both years were seen when rule L was tested\n\n" + report(x, max(x["day"]))
