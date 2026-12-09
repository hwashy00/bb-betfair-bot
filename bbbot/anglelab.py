"""Angle lab: every football lead through the same ROI-first test.

One pass per league builds, from games BEFORE each match: the live table + end-of-season labels (motivation.status:
dead / fight / chase / alive in a team's last 8 games), and each team's form (points vs Pinnacle-expected points,
shots-on-target difference, recent wins). Each angle picks a selection (home / draw / away / over 2.5 / under 2.5);
ROI is measured at prices you could get the day before (Bet365 / average / best opening; O/U 2.5 Bet365 opening only
exists from 2019), with ± SE, the [2012-19 | 2019+] split, and p = share of 500 random sets of bets (same number,
same selection type, same odds band, same period) doing as well."""
from __future__ import annotations

import math
from collections import Counter, defaultdict, deque

import numpy as np

from .devig import power
from .football import LEAGUES, connect
from .formscan import Roi
from .motivation import LATE, LINES, status
from .venues import DIV_CC, coords, km

COLS = ["season", "date", "home", "away", "fthg", "ftag", "hst", "ast", "ph", "pd", "pa", "pch", "pcd", "pca",
        "b365h", "b365d", "b365a", "avh", "avd", "ava", "mxh", "mxd", "mxa", "b365o", "b365u", "avo", "avu",
        "mxo", "mxu"]
PRICES = {"home": ("b365h", "avh", "mxh"), "draw": ("b365d", "avd", "mxd"), "away": ("b365a", "ava", "mxa"),
          "over": ("b365o", "avo", "mxo"), "under": ("b365u", "avu", "mxu")}
BOOKS = ("B365 open", "avg open", "best open")
BANDS = (1.5, 1.8, 2.1, 2.6, 3.5, 5.0)
SHUFFLES = 500
MOT = ("fight", "chase")


def _band(p):
    for i, b in enumerate(BANDS):
        if p < b:
            return i
    return len(BANDS)


def _form(g):
    """Features from a team's last games: (pts, xpts, sotd, won)."""
    f = {}
    if len(g) >= 5:
        g5 = g[-5:]
        f["short5"] = sum(x[1] for x in g5) - sum(x[0] for x in g5)
        f["sot5"] = sum(x[2] for x in g5) / 5
    if len(g) >= 3:
        g3 = g[-3:]
        f["won3"] = sum(x[3] for x in g3)
        f["sot3"] = sum(x[2] for x in g3) / 3
    return f


def short_ok(f):
    return f.get("short5", -9) >= 3 and f.get("sot5", -9) >= 0.5


def lucky(f, wins=3, sot=0.0):
    return f.get("won3", 0) >= wins and f.get("sot3", 9) < sot


# name -> function(ctx) -> list of selections ('home'/'draw'/'away'/'over'/'under')
def _angles():
    A = {}
    # motivation (labels only exist in each team's last 8 games)
    A["dead v dead: over"] = lambda c: ["over"] if c["sh"] == "dead" and c["sa"] == "dead" else []
    A["motivated v dead: over"] = lambda c: ["over"] if {c["sh"], c["sa"]} & set(MOT) and "dead" in (c["sh"], c["sa"]) else []
    A["six-pointer: draw"] = lambda c: ["draw"] if c["sh"] == "fight" and c["sa"] == "fight" else []
    A["six-pointer: under"] = lambda c: ["under"] if c["sh"] == "fight" and c["sa"] == "fight" else []
    A["fight v dead: back dead"] = lambda c: (["away"] if c["sh"] == "fight" and c["sa"] == "dead" else
                                              ["home"] if c["sa"] == "fight" and c["sh"] == "dead" else [])
    A["fight v dead: back fight"] = lambda c: (["home"] if c["sh"] == "fight" and c["sa"] == "dead" else
                                               ["away"] if c["sa"] == "fight" and c["sh"] == "dead" else [])
    # fade the lucky winner
    for wins, sot, tag in ((3, 0.0, "won 3, outshot"), (3, -1.0, "won 3, outshot by 1+/game"),
                           (2, -1.0, "won 2 of 3, outshot by 1+/game")):
        A[f"fade {tag}"] = (lambda w, s: lambda c: (["away"] if lucky(c["fh"], w, s) else [])
                            + (["home"] if lucky(c["fa"], w, s) else []))(wins, sot)
        A[f"fade {tag}: home lucky only"] = (lambda w, s: lambda c: ["away"] if lucky(c["fh"], w, s) else [])(wins, sot)
    # Harry's angle + combos
    A["short 3+/5, SOT ≥0.5"] = lambda c: (["home"] if short_ok(c["fh"]) else []) + (["away"] if short_ok(c["fa"]) else [])
    A["  + home only"] = lambda c: ["home"] if short_ok(c["fh"]) else []
    A["  + team motivated"] = lambda c: ((["home"] if short_ok(c["fh"]) and c["sh"] in MOT else [])
                                         + (["away"] if short_ok(c["fa"]) and c["sa"] in MOT else []))
    A["  + opponent lucky"] = lambda c: ((["home"] if short_ok(c["fh"]) and lucky(c["fa"], 2, 0.0) else [])
                                         + (["away"] if short_ok(c["fa"]) and lucky(c["fh"], 2, 0.0) else []))
    A["  + lower leagues"] = lambda c: [] if c["top5"] else ((["home"] if short_ok(c["fh"]) else [])
                                                           + (["away"] if short_ok(c["fa"]) else []))
    # fatigue: rest days / games in the last 8 days (all competitions once bffbdl has run, else league only)
    A["short rest ≤3d v opp ≥6d: back rested"] = lambda c: (
        (["away"] if _le(c["rest_h"], 3) and _ge(c["rest_a"], 6) else [])
        + (["home"] if _le(c["rest_a"], 3) and _ge(c["rest_h"], 6) else []))
    A["3+ games in 8d v opp ≤1: back fresher"] = lambda c: (
        (["away"] if c["g8_h"] >= 3 and c["g8_a"] <= 1 else []) + (["home"] if c["g8_a"] >= 3 and c["g8_h"] <= 1 else []))
    # travel
    A["away travelled 300km+: back home"] = lambda c: ["home"] if _ge(c["km"], 300) else []
    A["away travelled 500km+: back home"] = lambda c: ["home"] if _ge(c["km"], 500) else []
    A["away 300km+ on ≤3d rest: back home"] = lambda c: ["home"] if _ge(c["km"], 300) and _le(c["rest_a"], 3) else []
    return A


def _le(x, v):
    return x is not None and x <= v


def _ge(x, v):
    return x is not None and x >= v


def _rest(dates: list, d: str):
    """(days since the previous game, games in the 8 days before) from a sorted date list."""
    from bisect import bisect_left
    from datetime import date as _d
    i = bisect_left(dates, d)
    if i == 0:
        return None, 0
    today = _d.fromisoformat(d)
    prev = (today - _d.fromisoformat(dates[i - 1])).days
    g8 = sum(1 for x in dates[max(0, i - 6):i] if (today - _d.fromisoformat(x)).days <= 8)
    return (prev if prev <= 14 else None), g8


def run(path: str, seed: int = 5) -> str:
    db = connect(path)
    angles = _angles()
    last_season = db.execute("SELECT MAX(season) FROM fb").fetchone()[0]
    pools = defaultdict(list)                       # (book, sel, band, late) -> P/L of every possible bet
    picks = defaultdict(lambda: defaultdict(list))  # (angle, book) -> (sel, band, late) -> P/L
    roi = defaultdict(Roi)
    from .bffb import schedules
    geo = coords(db)
    sched_kind = Counter()
    for div, (good, releg) in LINES.items():
        sched = schedules(db, div)
        league_dates = defaultdict(list)
        cc = DIV_CC.get(div[0])
        rows = [dict(zip(COLS, r)) for r in db.execute(
            "SELECT " + ", ".join(f'"{c}"' for c in COLS) + " FROM fb WHERE div=? ORDER BY date, home", (div,))]
        by_season = defaultdict(list)
        for r in rows:
            by_season[r["season"]].append(r)
        top5 = div in ("E0", "D1", "I1", "SP1", "F1")
        for season, games in by_season.items():
            total = defaultdict(int)
            for r in games:
                total[r["home"]] += 1
                total[r["away"]] += 1
            table = {t: [0, 0, 0] for t in total}
            form = defaultdict(lambda: deque(maxlen=5))
            complete = season != last_season
            for r in games:
                h, a = r["home"], r["away"]
                hg, ag = r["fthg"], r["ftag"]
                late = season >= "1920"
                res = {"home": hg > ag, "draw": hg == ag, "away": hg < ag, "over": hg + ag >= 3, "under": hg + ag <= 2}
                # every possible bet at every book -> random baseline pools
                pl = {}
                for sel, cols in PRICES.items():
                    band_p = r[cols[1]] or r[cols[2]]  # band on the average (or best) opening price
                    if not band_p:
                        continue
                    for bk, col in zip(BOOKS, cols):
                        p = r[col]
                        if p and p > 1:
                            v = p - 1 if res[sel] else -1.0
                            pl[(sel, bk)] = (v, _band(band_p))
                            pools[(bk, sel, _band(band_p), late)].append(v)
                def lab(t):
                    return (status(t, table, total, good, releg) if complete and total[t] - table[t][2] <= LATE
                            else "early")
                d = r["date"][:10]
                rest = {}
                for t in (h, a):
                    full = sched.get(t)
                    if full and r["date"] >= "2016-02-01":
                        rest[t] = _rest(full, d)
                        sched_kind["all competitions (Betfair)"] += 1
                    else:
                        rest[t] = _rest(league_dates[t], d)
                        sched_kind["league games only"] += 1
                gh, ga_ = geo.get((cc, h)), geo.get((cc, a))
                ctx = {"sh": lab(h), "sa": lab(a), "fh": _form(list(form[h])), "fa": _form(list(form[a])),
                       "top5": top5, "rest_h": rest[h][0], "rest_a": rest[a][0], "g8_h": rest[h][1],
                       "g8_a": rest[a][1], "km": km(gh, ga_) if gh and ga_ else None}
                for name, fn in angles.items():
                    for sel in fn(ctx):
                        for bk in BOOKS:
                            if (sel, bk) in pl:
                                v, band = pl[(sel, bk)]
                                roi[(name, bk)].add(v, late)
                                picks[(name, bk)][(sel, band, late)].append(v)
                league_dates[h].append(d)
                league_dates[a].append(d)
                # update table + form after the match
                pc = (r["pch"], r["pcd"], r["pca"])
                fair = power(list(pc)) if all(pc) else None
                for t, gf, ga, i, sf, sa in ((h, hg, ag, 0, r["hst"], r["ast"]), (a, ag, hg, 2, r["ast"], r["hst"])):
                    table[t][0] += 3 if gf > ga else 1 if gf == ga else 0
                    table[t][1] += gf - ga
                    table[t][2] += 1
                    if fair and sf is not None and sa is not None:
                        pts = 3 if gf > ga else 1 if gf == ga else 0
                        form[t].append((pts, 3 * fair[i] + fair[1], sf - sa, int(gf > ga)))
    rng = np.random.default_rng(seed)
    pv = {}
    for key, cells in picks.items():
        actual = sum(sum(v) for v in cells.values())
        sims = np.zeros(SHUFFLES)
        for (sel, band, late), v in cells.items():
            pool = np.asarray(pools.get((key[1], sel, band, late), []), dtype=np.float32)
            if len(pool):
                sims += pool[rng.integers(0, len(pool), size=(SHUFFLES, len(v)))].sum(axis=1)
        pv[key] = float(np.mean(sims >= actual))
    out = ["🧪 ANGLE LAB · ROI at day-before prices, 22 leagues 2012/13 on",
           "ROI ± SE [2012-19|2019+] · p = share of 500 random same-odds bet sets doing as well (low = not luck) · "
           "★ ROI > 2.5 SE", "Motivation angles: completed seasons, each team's last 8 games.",
           "Rest days from: " + ", ".join(f"{k} {v}" for k, v in sched_kind.most_common()) +
           f" · travel: {len(geo)} teams placed (run venuesdl)", ""]
    for name in angles:
        n_any = max((roi[(name, bk)].n for bk in BOOKS if (name, bk) in roi), default=0)
        if not n_any:
            out.append(f"{name}: no bets")
            continue
        out.append(f"{name.upper() if not name.startswith('  ') else name}  (n{n_any})")
        for bk in BOOKS:
            if (name, bk) in roi and roi[(name, bk)].n:
                out.append(f"   {bk:10} n{roi[(name, bk)].n:<5} {roi[(name, bk)].text(pv.get((name, bk)))}")
    return "\n".join(out)
