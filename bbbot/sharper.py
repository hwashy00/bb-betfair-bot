"""Harry 30 Dec: 'build it' - are the bookies' night-before prices getting sharper for good, or is it just Christmas?

Rule L only makes sense while our price knows something the bookies' doesn't. The live check on 26-30 Dec found the bookies typically nearer to SP than we were; in 2025
it was the other way round. So, month by month, every horse (not just the bets) in jumps handicaps nobody came out of, best main bookie at 6pm, 20/1 or shorter:

  HOW FAR FROM SP: the typical miss, ours and the bookies', once each one's usual lean (the bookies' margin) is taken off. Same horses for both.
  THE PULL: where we and the bookies disagree about a horse against the rest of its race, how much of that gap SP then closed towards us. 0% = our opinion added nothing,
  100% = SP went all the way to our price. This is the one that matters.

The list's races (GB Class 4-5 and Ireland) apart from GB Class 1-3, because Christmas has a lot of good racing and the bookies price that better.

TO LOOK AT ONLY, nothing is switched on or off. Written down before running, on the list's races, each spell against THE SAME WEEKS a year before so Christmas can't fool it:
  THE EDGE IS SHRINKING if the pull is lower than a year ago by more than the give or take in spring (17 Mar-30 Apr) and in autumn (25 Sep-11 Dec)
  ONE OF THE TWO: a warning. NEITHER: it isn't, and the live days are down to Christmas or luck."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import bspguess, livecheck, ownlive, ownsp
from .bspguess import MAXP
from .classmark import LOW, classes
from .nowlist import YEARS
from .rulefour import named

LEAST = 100
SPELLS = (("SPRING, 17 March to 30 April", "03-17", "05-01"), ("AUTUMN, 25 September to 11 December", "09-25", "12-12"))
CHRISTMAS = ("12-26", "12-31")


def load(hist, hist_path: str, base) -> dict:
    out: dict = {k: [] for k in ("day", "race", "ours", "best", "sp", "listed", "live")}

    def add(*v):
        for c, a in zip(out, v):
            out[c].append(a)
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    info = {r: (str(d)[:10], c) for r, d, c in f.execute("SELECT race_id, MAX(date), MAX(cls) FROM features WHERE date >= ? GROUP BY race_id", (f"{YEARS[0]}-01-01",))}
    f.close()
    for year in YEARS:
        for region in ("GB", "IRE"):
            d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
            if not len(d["race"]):
                continue
            ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d)))
            del d
            print(f"  the bookies' prices, {region} {year}", flush=True)
            b, _w = bspguess.load(hist_path, base, year, region=region)
            gone = named(hist_path, set(b["race"]))
            for i, k in enumerate(zip(b["race"], b["horse"])):
                px = livecheck.main_only(b["now"][i])
                if k in ours and px and not gone.get(k[0]):
                    day, c = info.get(k[0], ("", None))
                    add(day, k[0], ours[k], max(px.values()), b["bsp"][i], region == "IRE" or c in LOW, False)
    tests = set(out["race"])
    cls = classes(hist.db)
    for r in livecheck.logged(hist)[0]:
        c = cls.get((r["day"], r["race"]))
        if r["race"] not in tests and r["px"] and r["sp"] > 1 and (r["region"] == "IRE" or c):
            add(r["day"], r["race"], r["ours"], max(r["px"].values()), r["sp"], r["region"] == "IRE" or c in LOW, True)
    return {k: np.array(v, object if k in ("day", "race") else bool if k in ("listed", "live") else float) for k, v in out.items()}


def pull(x: dict, m: np.ndarray) -> tuple[float, float]:
    """(how much of the gap between us and the bookies SP closed our way, give or take), each horse against the rest of its race."""
    _u, i = np.unique(x["race"][m].astype(str), return_inverse=True)
    n = np.bincount(i)
    gap, moved = np.log(x["best"][m] / x["ours"][m]), np.log(x["best"][m] / x["sp"][m])
    gap, moved = gap - (np.bincount(i, gap) / n)[i], moved - (np.bincount(i, moved) / n)[i]
    s = (gap ** 2).sum()
    b = float((gap * moved).sum() / s)
    return b, 2 * float(np.sqrt((np.bincount(i, gap * (moved - b * gap)) ** 2).sum()) / s)


def miss(p, sp) -> float:
    a = np.log(p / sp)
    return float(np.exp(np.median(np.abs(a - np.median(a)))) - 1)


def report(x: dict) -> str:
    ok = (x["best"] > 1) & (x["best"] <= MAXP) & (x["sp"] > 1) & (x["ours"] > 1)
    x = {k: v[ok] for k, v in x.items()}
    day, li = x["day"].astype(str), x["listed"]
    md = np.array([d[5:] for d in day])

    def row(lab, m):
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        p, g = pull(x, m)
        return f"  {lab}: {int(m.sum())} horses · from SP: us {miss(x['ours'][m], x['sp'][m]):.0%}, bookies {miss(x['best'][m], x['sp'][m]):.0%} · THE PULL {p:+.0%} (give or take {g:.0%})"
    out = ["TO LOOK AT ONLY", "", "ARE THE BOOKIES GETTING SHARPER? · jumps handicaps nobody came out of, best main bookie at 6pm the night before, 20/1 or shorter",
           "  the pull = where we disagree with the bookies, how much of the gap SP closed our way (0% = we add nothing)", "\nTHE LIST'S RACES (GB Class 4-5 and Ireland), MONTH BY MONTH"]
    for k in sorted({d[:7] for d in day}):
        m = li & np.char.startswith(day, k)
        out += [row(k, m & ~x["live"])] + ([row(f"{k}, the live days", m & x["live"])] if (m & x["live"]).any() else [])
    out.append("\nTHE LIST'S RACES, THE SAME WEEKS A YEAR APART")
    falls = []
    for lab, a, z in SPELLS:
        got = []
        out.append(f"  {lab}")
        for y in YEARS:
            m = li & ~x["live"] & np.char.startswith(day, str(y)) & (md >= a) & (md < z)
            out.append("  " + row(str(y), m))
            got.append(pull(x, m) if m.sum() >= LEAST else None)
        if None not in got:
            (p, g), (q, h) = got
            gt = float(np.hypot(g, h))
            falls.append(q - p < -gt)
            out.append(f"    changed by {q - p:+.0%} (give or take {gt:.0%})")
    xm = (md >= CHRISTMAS[0]) & (md < CHRISTMAS[1])
    out.append("\nCHRISTMAS, 26 to 30 December")
    for y in YEARS:
        m = xm & np.char.startswith(day, str(y))
        out += [row(f"{y}, the list's races", m & li), row(f"{y}, GB Class 1-3", m & ~li)]
    out.append("\nGB CLASS 1-3, THE REST OF THE YEAR")
    out += [row(str(y), ~li & ~xm & np.char.startswith(day, str(y))) for y in YEARS]
    out.append("\nVERDICT (written down before running): " + ("TOO FEW TO SAY" if len(falls) < len(SPELLS) else "THE EDGE IS SHRINKING" if all(falls) else "A WARNING: DOWN IN ONE OF THE TWO" if any(falls)
                                                              else "NOT SHRINKING, year on year"))
    return "\n".join(out)


def run(hist, hist_path: str, base) -> str:
    x = load(hist, hist_path, base)
    return report(x) if len(x["race"]) else "No night-before prices found."
