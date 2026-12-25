"""Harry 25 Dec: 'pace analysis ... we've only tried at Betfair prices, but this is where bookies could miss it night before' and 'times too,
so strong times in strong pace, similar track'.

Do the bookies miss pace or times when they price up the night before? GB jumps handicaps, 17 March - December 2025, best bookie price at 6pm
the night before (20/1 or shorter) against Betfair SP. Each group is also set against every horse at about the same price, because
outsiders lose more against SP than favourites whatever you do.

  TIMES    rule I's figure: a past run's time against the track's standard, after class, going and weight (standards from earlier years only);
           each horse's best from its last 5 timed runs in the past year at today's KIND of track. 'Strong pace' = that race had 2+ natural leaders.
  SET-UP   how the horse usually runs (last 6 known), how many leaders today, sharp track or not - pacesp.py / harryread.py's grid.

JUDGED, written down before running, two ideas:
  A  the quickest in the race on STRONG-PACE times at similar tracks (2+ runners with one)
  B  the set-up suits it best (the grid's +2, all at sharp tracks: the lone leader, and handy horses when nothing leads)
Each needs 100+ bets on both halves of the tracks. BOOKIES MISS IT = better than same-priced horses by more than the give or take on both.
WORTH BACKING = that, and worth over 0 by more than the give or take on both. Also shown: whether either makes rule L's bets better.
2026 has never been opened for this (BB_FINAL=1, once, and only for something that is worth backing).

--nonhcap (Harry 25 Dec: 'test for non handicaps ... I want to target the high grade stuff'): the same in GB and Irish jumps NON-handicaps (no
hunter chases). There are nowhere near 100 bets a half in Graded and Listed races in one year, so A and B are JUDGED on all of them, and
Graded / Listed / Class 1 is shown on its own, both halves together - to see, not judged. There is no rule L there, so that part goes."""
from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from . import bspguess, ownlive, ownsp, steam
from .bspguess import MAXP, MIN_N, value
from .courses import _clean
from .courses import group as _group
from .harryread import GRID
from .market2h import give_take
from .pacesp import setups, sharp

BANDS = (0, 3, 4.5, 6, 8, 11, 15, 21.01)


def _num(x) -> float | None:
    try:
        t = str(x).strip()
        m, s = t.split(":") if ":" in t else (0, t)
        return int(m) * 60 + float(s)
    except ValueError:
        return None


def figures(rows: list[dict], scen: dict) -> dict:
    """{horse: [(day, figure, kind of track, strong pace?), ...]} oldest first. Minus = quicker. rows from rules.race_time_flags."""
    from .rules import LB_SPF
    out = defaultdict(list)
    for r in sorted((r for r in rows if r["code"] in ("H", "C") and r.get("rating") is not None), key=lambda r: (r["day"], str(r["off"]))):
        kind = _group(r["course"], "Hurdle")
        for x in r["runners"]:
            t, w = _num(x.get("time")), _num(x.get("weight_lbs"))
            if t and w and x.get("horse_id"):
                out[x["horse_id"]].append((str(r["day"])[:10], r["rating"] + t / r["dist"] - r["spf"] - LB_SPF * (w - 154), kind, scen.get(r.get("race_id")) == 1))
    return out


def ranks(race, horse, course, day, figs: dict) -> dict:
    """Place in the race (1 = quickest, 0 = no figure or nothing to compare with) on similar-track times, and on strong-pace ones only."""
    n = len(race)
    out = {k: np.zeros(n, int) for k in ("any", "strong")}
    by = defaultdict(list)
    for i, r in enumerate(race):
        by[r].append(i)
    for ix in by.values():
        d = str(day[ix[0]])[:10]
        since, kind = (date.fromisoformat(d) - timedelta(days=365)).isoformat(), _group(_clean(str(course[ix[0]])), "Hurdle")
        got: dict = {"any": {}, "strong": {}}
        for i in ix if kind else ():
            same = [x for x in [x for x in figs.get(horse[i], ()) if since <= x[0] < d][-5:] if x[2] == kind]
            for k, s in (("any", same), ("strong", [x for x in same if x[3]])):
                if s:
                    got[k][i] = min(x[1] for x in s)
        for k, need in (("any", 3), ("strong", 2)):
            if len(got[k]) >= need:
                for place, i in enumerate(sorted(got[k], key=got[k].get), 1):
                    out[k][i] = place
    return out


def report(b: dict, rk: dict, pc, st, shp, ours, high=None) -> str:
    """b: night-before prices (bspguess.build). rk, pc, st, shp, ours: one per horse in b. high: non-handicaps - which are in high-grade races."""
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in b["course"]], bool)
    best, sp, race, won = b["best"], b["bsp"], b["race"], b["won"]
    v, ok = value(best, sp), best <= MAXP
    if ok.sum() < 500:
        return f"Only {int(ok.sum())} horses with full night-before prices - not enough."
    band = np.digitize(best, BANDS)
    extra = np.zeros(len(v))
    for h in (held, ~held):
        for k in set(band[ok]):
            m = ok & h & (band == k)
            if m.any():
                extra[m] = v[m] - v[m].mean()
    known = pc != None  # noqa: E711
    grid = np.array([GRID[p][0 if s else 1][x] if p is not None and x is not None else -9 for p, x, s in zip(pc, st, shp)])
    lone = known & (pc == "lone leader")

    def h2(x, m, sign=True):
        return f"{x[m].mean():+.1%} (give or take {give_take(x[m], race[m]):.1%}, n{int(m.sum())})" if m.sum() >= 30 else f"too few (n{int(m.sum())})"

    def row(lab, m):
        m = m & ok
        s = f"  {lab}\n     worth: test {h2(v, m & ~held)} · held-back {h2(v, m & held)}"
        if (m & held).sum() >= 30 and (m & ~held).sum() >= 30:
            s += f"\n     v same-priced horses: test {h2(extra, m & ~held)} · held-back {h2(extra, m & held)}"
        if m.any():
            s += f"\n     went off shorter {(sp[m] < best[m]).mean():.0%} · middle price {np.median(best[m]):.1f} -> SP {np.median(sp[m]):.1f} · {int(won[m].sum())} won v {(1 / sp[m]).sum():.1f} expected"
        return s
    A, B, L = rk["strong"] == 1, grid == 2, ~np.isnan(ours) & (best >= ownsp.EDGE * np.nan_to_num(ours, nan=1e9))

    def grade_part(hi):
        def one(lab, m):
            m = m & ok & hi
            if m.sum() < 30:
                return f"  {lab}: too few (n{int(m.sum())})"
            return (f"  {lab}: worth {h2(v, m)} · v same-priced horses {h2(extra, m)} · went off shorter {(sp[m] < best[m]).mean():.0%} · "
                    f"{int(won[m].sum())} won v {(1 / sp[m]).sum():.1f} expected")
        return [f"\n3. HIGH GRADE ONLY - Graded, Listed and other Class 1: {len(set(race[hi]))} races, all tracks together (to see, not judged: too few to split)",
                one("every horse", ok), one("A. quickest on strong-pace times at similar tracks", A), one("quickest at similar tracks, any pace", rk["any"] == 1),
                one("2nd or 3rd quickest at similar tracks", (rk["any"] == 2) | (rk["any"] == 3)), one("B. set-up suits it best", B),
                one("lone leader, any track", lone & (st == "F")), one("held up, strong pace", known & (pc == "strong") & (st == "H")), one("set-up against it (grid below 0)", (grid < 0) & (grid > -9))]
    out = ["DO THE BOOKIES MISS PACE OR TIMES THE NIGHT BEFORE? " + ("GB jumps handicaps" if high is None else
           "GB and Irish jumps NON-HANDICAPS (no hunter chases)") + " · best bookie price at 6pm the night before, 20/1 or shorter · 'worth' = that price "
           "against Betfair SP (over 0 = a good bet)",
           f"  {len(set(race))} races · a similar-track time for {(rk['any'] > 0).mean():.0%} of runners, one from a strong-pace race for {(rk['strong'] > 0).mean():.0%} · "
           f"pace known in {known.mean():.0%}",
           row("EVERY HORSE", ok), "\n1. TIMES", row("A. QUICKEST ON STRONG-PACE TIMES at similar tracks (judged)", A), row("  ... and today's race has a strong pace too", A & (pc == "strong")),
           row("quickest at similar tracks, any pace", rk["any"] == 1), row("2nd or 3rd quickest at similar tracks, any pace", (rk["any"] == 2) | (rk["any"] == 3)),
           "\n2. PACE SET-UP", row("B. SET-UP SUITS IT BEST (judged)", B), row("lone leader, sharp track", lone & (st == "F") & shp), row("lone leader, other tracks", lone & (st == "F") & ~shp),
           row("held up, strong pace", known & (pc == "strong") & (st == "H")), row("set-up all against it (held up at a sharp track, no strong pace)", grid == -2),
           *([] if high is None else grade_part(high)), *([] if high is not None else [
           "\n3. RULE L'S BETS (25%+ bigger than our price), split up", row("all of them", L), row("quickest or 2nd quickest at similar tracks", L & np.isin(rk["any"], (1, 2))),
           row("has a time, but 3rd or worse", L & (rk["any"] >= 3)), row("set-up suits (grid +1 or +2)", L & (grid >= 1)), row("set-up against it (grid below 0)", L & (grid < 0) & (grid > -9))]),
           "\nJUDGED:"]
    for lab, m in (("A. strong-pace times", A), ("B. set-up suits", B)):
        qs = [m & ok & ~held, m & ok & held]
        if min(q.sum() for q in qs) < MIN_N:
            out.append(f"  {lab}: TOO FEW TO JUDGE ({int(qs[0].sum())} test, {int(qs[1].sum())} held-back; needs {MIN_N} on each)")
            continue
        miss, pays = ([bool(x[q].mean() > give_take(x[q], race[q])) for q in qs] for x in (extra, v))
        yn = lambda z: " · ".join(f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), z))  # noqa: E731
        out.append(f"  {lab}: " + ("WORTH BACKING" if all(miss + pays) else "BOOKIES MISS IT, but not by enough to bet" if all(miss) else "NO - the bookies don't miss it")
                   + f"\n     better than same-priced horses: {yn(miss)}\n     worth over 0: {yn(pays)}")
    return "\n".join(out)


def run(hist, base, nonhcap: bool = False) -> str:
    from .rules import race_time_flags
    path, year = str(base / "history.sqlite"), 2026 if steam.FINAL else 2025
    print("  working out every past run's time figure (standards from earlier years)", flush=True)
    try:
        scen = dict(hist.db.execute("SELECT race_id, scen FROM pace_races"))
    except sqlite3.OperationalError:
        scen = {}
    figs = figures(race_time_flags(hist.db, tracks=None, source="careers", walk=True), scen)
    print(f"  {len(figs)} horses with times · pace known for {len(scen)} past races", flush=True)
    if nonhcap:
        return _nonhcap(hist, base, path, year, figs)
    print("  rule L's prices", flush=True)
    d = ownsp.table(path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01")
    d["ours"] = ownsp.apply(ownlive.model(path, base), d)
    d["pc"], d["st"] = setups(path, d)
    d["shp"] = np.array([sharp(c, h == 1) for c, h in zip(d["course"], d["X"][:, len(ownsp.BASE)])], bool)
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    print("  now the bookies' prices", flush=True)
    b, _why = bspguess.load(path, base, year)
    if not len(b["bsp"]):
        return "No night-before prices found."
    ix = [at.get(k) for k in zip(b["race"], b["horse"])]

    def pick(k, none, kind):
        return np.array([none if i is None else d[k][i] for i in ix], kind)
    days = dict(hist.db.execute("SELECT race_id, date FROM races2 WHERE date >= ?", (f"{year}-01-01",)))
    rk = ranks(b["race"], b["horse"], b["course"], [days.get(r, f"{year}-01-01") for r in b["race"]], figs)
    txt = report(b, rk, pick("pc", None, object), pick("st", None, object), pick("shp", False, bool), pick("ours", np.nan, float))
    return (ownsp.opened(path, "--missed") + "\n" if steam.FINAL and not txt.startswith("Only") else "") + txt


def _nonhcap(hist, base, path: str, year: int, figs: dict) -> str:
    parts = []
    for region in ("GB", "IRE"):
        print(f"  now the bookies' prices, {region}", flush=True)
        parts.append(bspguess.load(path, base, year, hcap=0, region=region)[0])
    b = {k: np.concatenate([p[k] for p in parts]) for k in ("race", "horse", "course", "bsp", "won", "best", "F")}
    if not len(b["bsp"]):
        return "No night-before prices found."
    who = dict(race=b["race"], horse=b["horse"], ids=np.unique(b["race"].astype(str), return_inverse=True)[1])
    pc, st = setups(path, who)
    shp = np.array([sharp(c, h == 1) for c, h in zip(b["course"], b["F"][:, 0])], bool)
    days = dict(hist.db.execute("SELECT race_id, date FROM races2 WHERE date >= ?", (f"{year}-01-01",)))
    rk = ranks(b["race"], b["horse"], b["course"], [days.get(r, f"{year}-01-01") for r in b["race"]], figs)
    txt = report(b, rk, pc, st, shp, np.full(len(pc), np.nan), high=b["F"][:, bspguess.FACTS.index("class")] <= 5)     # 1-3 graded, 4 Listed, 5 other Class 1
    return (ownsp.opened(path, "--missed --nonhcap") + "\n" if steam.FINAL and not txt.startswith("Only") else "") + txt
