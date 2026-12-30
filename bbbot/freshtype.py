"""Harry 30 Dec: 'we need to filter which horses can run fresh or not. Most horses need a run and their fitness increases each race, but some love coming back
fresh then fall off. Test it without looking at price before.' And: 'we don't want to be backing first-time-outers from a break really.'

So each horse is typed from HOW IT RAN, never from what price it was. FRESH = first run after 60+ days off (jumps and bumpers; a first-ever run isn't one).
For each past spell (a fresh run and the next one or two runs inside 60 days of each other) take the Racing Post rating of the fresh run less the average of the
second and third runs back. A run it didn't finish counts as 15lb below its usual. Over its past spells, never the one it is in now:
  GOES FRESH   2+ spells, fresh run 4lb or more BETTER on average
  NEEDS A RUN  2+ spells, fresh run 4lb or more WORSE on average
  NO CLEAR TYPE / NOT ENOUGH TO TELL  the rest
Handicap hurdles and chases, GB and Ireland, jumps season, 2016-24, Betfair SP 20/1 or shorter. Each % is how many more or fewer winners than horses at the same
price. 2025 and 2026 stay shut.

JUDGED, written down before running, 100+ of each on each half of the tracks:
  1. BACK FROM A BREAK: goes-fresh types win more than needs-a-run types, on both halves, and overall by more than the give or take
  2. SECOND AND THIRD RUN BACK: goes-fresh types win less than their price says, on both halves, and overall by more than the give or take
1 is the one that matters: a YES and it goes on rule L's bets at night-before prices. Everything else is to look at only."""
from __future__ import annotations

import sqlite3
from datetime import date

import numpy as np

from . import season
from .backed import halves
from .bspguess import MAXP
from .ltoexposed import expected, short

FIRST, LAST, HISTORY = "2016-01-01", "2025-01-01", "2014-01-01"
BREAK, GAP, SPELLS, FLOP, ENOUGH = 60, 4.0, 2, 15.0, 100
FRESH, NEEDS, NONE, FEW = "goes fresh", "needs a run", "no clear type", "not enough to tell"


def career(runs: list) -> list:
    """runs = one horse's (day, race, won, finished, lengths, rating, mark), oldest first. For each: (race, days off or None, which run back it is - 1 = the fresh
    one, 0 = not in a spell that began with a break -, its type going INTO that race, its average fresh-less-later over the spells before)."""
    out, spells, now, usual, prev, nth = [], [], None, [], None, 0
    for day, rid, _won, done, _btn, rpr, _mark in runs:
        d = date.fromisoformat(day)
        off = None if prev is None else (d - prev).days
        if off is not None and off >= BREAK:
            if now and now[0] is not None and now[1]:
                spells.append(now[0] - float(np.mean(now[1])))
            nth, now = 1, [None, []]
        elif nth:
            nth += 1
        gaps = spells[:]
        kind = FEW if len(gaps) < SPELLS else FRESH if np.mean(gaps) >= GAP else NEEDS if np.mean(gaps) <= -GAP else NONE
        out.append((rid, off, nth, kind, float(np.mean(gaps)) if gaps else np.nan))
        score = float(rpr) if done and rpr is not None and rpr == rpr and rpr > 0 else (float(np.median(usual)) - FLOP if usual else None)
        if done and rpr is not None and rpr == rpr and rpr > 0:
            usual.append(float(rpr))
        if now is not None and nth == 1:
            now[0] = score
        elif now is not None and nth in (2, 3) and score is not None:
            now[1].append(score)
        prev = d
    return out


def load(hist_path: str, base) -> dict:
    from .forgotten import careers
    db = sqlite3.connect(hist_path, timeout=60)
    reg = dict(db.execute("SELECT race_id, region FROM races2 WHERE date >= ? AND date < ?", (FIRST, LAST)))
    runs, _field = careers(db, HISTORY, LAST)
    db.close()
    print(f"  {len(runs)} horses' careers read", flush=True)
    typed = {(h, c[0]): c[1:] for h, v in runs.items() for c in career(v)}
    del runs
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    got = f.execute("SELECT race_id, horse_id, course, date, code, bsp, won FROM features WHERE hcap=1 AND code IN ('H','C') AND date >= ? AND date < ? AND bsp > 1 AND bsp <= ?",
                    (FIRST, LAST, MAXP)).fetchall()
    f.close()
    rows = []
    for r, h, c, d, k, b, w in got:
        t = typed.get((h, r))
        if t is None or t[0] is None or reg.get(r) not in ("GB", "IRE") or (season.only() and not season.on(d)):      # a first-ever run has no break to speak of
            continue
        rows.append((r, str(c), str(d)[:10], k == "H", b, w == 1, t[0], t[1], t[2], t[3], reg[r]))
    names = ("race", "course", "day", "hurdle", "bsp", "won", "off", "nth", "kind", "gap", "region")
    kinds = dict(hurdle=bool, won=bool, bsp=float, off=float, nth=float, gap=float)
    return {k: np.array(v, kinds.get(k, object)) for k, v in zip(names, zip(*rows))} if rows else {}


def report(x: dict) -> str:
    held, n = halves(x["course"]), len(x["race"])
    e = expected(x["bsp"], x["won"], np.ones(n, bool))
    fresh, later = x["off"] >= BREAK, np.isin(x["nth"], (2, 3))
    kind = {k: x["kind"] == k for k in (FRESH, NEEDS, NONE, FEW)}

    def row(lab, m):
        if m.sum() < ENOUGH:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        back = np.where(x["won"][m], (x["bsp"][m] - 1) * 0.98, -1.0).mean()
        return f"  {lab} (n{int(m.sum())}): {a:+.1%} (give or take {g:.1%}) · {int(x['won'][m].sum())} won v {e[m].sum():.0f} · every one backed at SP {back:+.1%}"

    def three(lab, m):
        return [row(lab, m), "   " + row("test tracks", m & ~held), "   " + row("held-back tracks", m & held)]
    out = [f"WHO GOES WELL FRESH · handicap hurdles and chases, GB and Ireland, jumps season 2016-24, SP 20/1 or shorter · {n} runners",
           "  typed from how each horse ran in its past spells, never from its price · each % is more or fewer winners than horses at the same price",
           f"  of the {int(fresh.sum())} back from a break: " + " · ".join(f"{k} {(fresh & m).sum() / max(fresh.sum(), 1):.0%}" for k, m in kind.items()),
           "\nJUDGED 1 · BACK FROM A BREAK (60+ days)"]
    A, B, C = fresh & kind[FRESH], fresh & kind[NEEDS], later & kind[FRESH]
    out += three("GOES FRESH types", A) + three("NEEDS A RUN types", B)
    out += ["\nJUDGED 2 · SECOND AND THIRD RUN BACK"] + three("GOES FRESH types", C)
    out += ["\nTO LOOK AT ONLY", row("every runner back from a break", fresh), row("every runner not back from a break", ~fresh),
            row("back from a break, no clear type", fresh & kind[NONE]), row("back from a break, not enough to tell", fresh & kind[FEW])]
    out += [row(f"back from a break of {lab}", fresh & (x["off"] >= a) & (x["off"] < b)) for lab, a, b in (("60 to 119 days", 60, 120), ("120 to 199 days", 120, 200), ("200 days or more", 200, 1e9))]
    out += [row("needs-a-run types, second and third run back", later & kind[NEEDS]), row("needs-a-run types, fourth run back or later", (x["nth"] >= 4) & kind[NEEDS]),
            row("goes-fresh types, fourth run back or later", (x["nth"] >= 4) & kind[FRESH])]
    for lab, m in (("GB", x["region"] == "GB"), ("Ireland", x["region"] == "IRE"), ("hurdles", x["hurdle"]), ("chases", ~x["hurdle"])):
        out += [row(f"{lab}: goes-fresh types back from a break", A & m), row(f"{lab}: needs-a-run types back from a break", B & m)]
    strong = fresh & ~np.isnan(x["gap"]) & ~kind[FEW]
    out += [row("fresh run 8lb+ better in the past, back from a break", strong & (x["gap"] >= 8)), row("fresh run 8lb+ worse in the past, back from a break", strong & (x["gap"] <= -8))]
    out.append("\nJUDGED:")
    if min(int((m & h).sum()) for m in (A, B, C) for h in (held, ~held)) < ENOUGH:
        return "\n".join(out + [f"  TOO FEW TO JUDGE ({ENOUGH} of each needed on each half)"])
    (a, ga), (b, gb), (c, gc) = short(x, e, A), short(x, e, B), short(x, e, C)
    gt = float(np.hypot(ga, gb))
    both = all(short(x, e, A & h)[0] > short(x, e, B & h)[0] for h in (held, ~held))
    one = both and a - b > gt
    two = all(short(x, e, C & h)[0] < 0 for h in (held, ~held)) and c < -gc
    out += [f"  goes-fresh types better than needs-a-run types back from a break by {a - b:+.1%} (give or take {gt:.1%})",
            f"  1. the type tells you who's ready first time back: {'YES' if one else 'NO'}", f"  2. goes-fresh types fall off second and third run back: {'YES' if two else 'NO'}",
            f"  HARRY'S IDEA: {'RIGHT - next, put it on rule L' + chr(39) + 's bets' if one else 'NOT SHOWN'}"]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    x = load(hist_path, base)
    return report(x) if x else "No runners found."
