"""Harry 27 Dec: 'did we ever run a test at speed related weights?' ... 'I don't think we tested it at night before prices'.

Times at the night-before price were tested (missed.py: level with SP), but with each time only corrected for what the horse carried THEN. This corrects
it for what it carries TODAY as well: the same figure 10lb lower is about 1.2s better over 2m. Jumps handicaps, the bookies' 6pm price against Betfair SP.
Figure: best of the horse's last 5 timed runs in a year that were at the same sort of track, less 0.0075 s/f a lb off its back since.

JUDGED, written down before running, on GB 2025:
  A. IS TODAY'S WEIGHT WORTH ADDING? Horses it makes the quickest (and who weren't before) shorten more than the ones they push out, on both halves of
     the tracks, and overall by more than the give or take.
  B. IS IT A BET BY ITSELF? The quickest after today's weight, best price at 6pm, 20/1 or shorter: worth over 0 against SP by more than the give or take
     on both halves, 100+ on each.
Then IRELAND 2025 has to agree (same direction). A pass on A only changes the clock on rule L's list; rule L's bets stay as they are. 2026 is opened once
(BB_FINAL=1), only after a pass. GB 2026 has been seen before for quickest-on-times, though never with today's weight."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from . import bspguess, ownlive, ownsp, patterns, steam
from .backed import halves
from .bspguess import MAXP, MIN_N, value
from .courses import _clean
from .market2h import give_take
from .missed import _group
from .rules import LB_SPF


def places(race, horse, course, day, wt, figs: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(place on times as the clock does it now, place after today's weight, lb more (+) or less (-) than when it ran its best time)"""
    n = len(race)
    old, new, swing = np.zeros(n, int), np.zeros(n, int), np.full(n, np.nan)
    by = defaultdict(list)
    for i, r in enumerate(race):
        by[r].append(i)
    for ix in by.values():
        d = str(day[ix[0]])[:10]
        since, kind = (date.fromisoformat(d) - timedelta(days=365)).isoformat(), _group(_clean(str(course[ix[0]])), "Hurdle")
        a, b = {}, {}
        for i in ix if kind else ():
            same = [x for x in [x for x in figs.get(horse[i], ()) if since <= x[0] < d][-5:] if x[2] == kind]
            if same and wt[i] == wt[i]:
                top = min(same, key=lambda x: x[1])
                a[i], b[i], swing[i] = top[1], top[1] + LB_SPF * (wt[i] - 154), wt[i] - top[3]
        if len(a) >= 3:
            for got, out in ((a, old), (b, new)):
                for place, i in enumerate(sorted(got, key=got.get), 1):
                    out[i] = place
    return old, new, swing


def figures(rows: list[dict]) -> dict:
    """missed.figures, with the weight it carried in the last place."""
    from .missed import _num
    out = defaultdict(list)
    for r in sorted((r for r in rows if r["code"] in ("H", "C") and r.get("rating") is not None), key=lambda r: (r["day"], str(r["off"]))):
        kind = _group(r["course"], "Hurdle")
        for x in r["runners"]:
            t, w = _num(x.get("time")), _num(x.get("weight_lbs"))
            if t and w and x.get("horse_id"):
                out[x["horse_id"]].append((str(r["day"])[:10], r["rating"] + t / r["dist"] - r["spf"] - LB_SPF * (w - 154), kind, w))
    return out


def report(b: dict, old, new, swing, ours, where: str) -> tuple[str, bool | None, bool | None]:
    """(text, A, B). None = too few to judge."""
    x, _ok = patterns.moved(b)
    held, race, best, bsp = halves(b["course"]), b["race"], b["best"], b["bsp"]
    ok, v = best <= MAXP, value(best, bsp)

    def row(lab, m):
        m = m & ok
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda y, q: f"{y[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab} (n{int(m.sum())})\n     worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}; test {h(v, m & ~held)}, held-back {h(v, m & held)})"
                f" · v same-priced horses {x[m].mean():+.1%} · went off shorter {(bsp[m] < best[m]).mean():.0%} · {int(b['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected")
    up, out_ = (new == 1) & (old != 1), (old == 1) & (new != 1)
    L = ~np.isnan(ours) & (best >= ownsp.EDGE * np.nan_to_num(ours, nan=1e9))
    txt = [f"{where}: {len(set(race))} races, {len(bsp)} horses with every price, {int((new > 0).sum())} with a time to rank", row("EVERY HORSE", ok),
           row("QUICKEST AFTER TODAY'S WEIGHT (judged, B)", new == 1), row("quickest as the clock does it now", old == 1), row("quickest only because of today's weight", up),
           row("quickest before, but today's weight takes it away", out_), row("quickest after today's weight, and 7lb+ lower than when it ran it", (new == 1) & (swing <= -7)),
           "  RULE L'S BETS (to look at only)", row("  all of them", L), row("  quickest two after today's weight", L & np.isin(new, (1, 2))), row("  quickest two as now (the clock)", L & np.isin(old, (1, 2))),
           row("  has a time, but neither", L & (new > 2) & (old > 2))]
    gaps, few = [], False
    for h in (~held, held, np.ones(len(x), bool)):
        p, q = up & ok & h, out_ & ok & h
        few |= min(p.sum(), q.sum()) < 40
        gaps.append((x[p].mean() - x[q].mean(), np.hypot(give_take(x[p], race[p]), give_take(x[q], race[q]))) if min(p.sum(), q.sum()) > 1 else (0.0, 1.0))
    A = None if few else bool(min(g for g, _s in gaps[:2]) > 0 and gaps[2][0] > gaps[2][1])
    B, parts = [], []
    for h in (~held, held):
        m = (new == 1) & ok & h
        B.append(None if m.sum() < MIN_N else bool(v[m].mean() > give_take(v[m], race[m])))
        parts.append(f"{v[m].mean():+.1%}" if m.any() else "none")
    B = None if None in B else all(B)
    say = lambda r: "TOO FEW" if r is None else "YES" if r else "NO"  # noqa: E731
    txt += [f"  A. today's weight worth adding? {say(A)} · the ones it brings in shorten more than the ones it pushes out by: test {gaps[0][0]:+.1%} · held-back {gaps[1][0]:+.1%} · both {gaps[2][0]:+.1%} (give or take {gaps[2][1]:.1%})",
            f"  B. a bet by itself? {say(B)} · test {parts[0]} · held-back {parts[1]}"]
    return "\n".join(txt), A, B


def run(hist_path: str, base) -> str:
    from .rules import race_time_flags
    y = 2026 if steam.FINAL else 2025
    print("  every past run's time figure (standards from earlier years)", flush=True)
    db = sqlite3.connect(hist_path, timeout=120)
    figs = figures(race_time_flags(db, tracks=None, source="careers", walk=True))
    days = dict(db.execute("SELECT race_id, date FROM races2 WHERE date >= ? AND date < ?", (f"{y}-01-01", f"{y + 1}-01-01")))
    db.close()
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    lbs = {(r, h): w for r, h, w in f.execute("SELECT race_id, horse_id, wt FROM features WHERE hcap=1 AND date >= ? AND date < ?", (f"{y}-01-01", f"{y + 1}-01-01")) if w}
    f.close()
    out, As, Bs = [], [], []
    for region, where in (("GB", f"GB HANDICAPS {y}"), ("IRE", f"IRISH HANDICAPS {y}")):
        d = ownsp.table(hist_path, base, first=f"{y}-01-01", last=f"{y + 1}-01-01", region=region)
        at = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        print(f"  the bookies' prices, {region} {y}", flush=True)
        b = bspguess.load(hist_path, base, y, region=region)[0]
        if not b or len(b["bsp"]) < 200:
            out.append(f"{where}: not enough night-before prices")
            As.append(None)
            Bs.append(None)
            continue
        keys = list(zip(b["race"], b["horse"]))
        wt = np.array([lbs.get(k, np.nan) for k in keys], float)
        old, new, swing = places(b["race"], b["horse"], b["course"], [days.get(r, f"{y}-01-01") for r in b["race"]], wt, figs)
        t, A, B = report(b, old, new, swing, np.array([at.get(k, np.nan) for k in keys], float), where)
        out.append(t)
        As.append(A)
        Bs.append(B)
    ire = lambda r: {True: "agrees", False: "doesn't back it up", None: "too few to say"}[r]  # noqa: E731
    fin = lambda rs: "TOO FEW" if rs[0] is None else "NO" if not rs[0] else "PASSED IN GB, " + ("AND IRELAND AGREES" if rs[1] else f"but Ireland {ire(rs[1])}")  # noqa: E731
    out.append(f"JUDGED:\n  A. add today's weight to the clock? {fin(As)}\n  B. a bet by itself? {fin(Bs)}")
    return (ownsp.opened(hist_path, "--todayweight") + "\n" if steam.FINAL else "") + "\n\n".join(out)
