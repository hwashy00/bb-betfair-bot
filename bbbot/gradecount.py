"""Harry 2 Jan 2027: 'do it' - the count before building our own grade for every run (docs/GRADES.md). No bets and no bookie prices: is there a gap to fill, and how far can one run be trusted?

1. WHO HAS NO RACING POST RATING (RPR)? Every jumps run in Britain and Ireland, year by year and by how it finished.
2. DOES THE GAP COST US? Every runner in the list's races in 2025 (handicaps, GB Class 4-5 and Ireland), split by its last run over jumps: rated / finished but no rating / didn't finish.
   How far was our price from Betfair SP on each, against rated ones at the same SP?
3. HOW MUCH OF A JUMP DOES A HORSE KEEP? 2016-23. A horse's usual = the middle of its last 6 ratings. When it runs well above or below that, where is its next rating? By how many runs it had had.
   Horses that ran to their usual are the yardstick, because some are improving or going the other way anyway. Only horses that got a rating next time can count.
4. EASY WINS: next rating against this one, won easily (by the comment) v other winners.

WRITTEN DOWN BEFORE RUNNING. THERE'S A GAP WORTH FILLING if in 2 the finished-but-unrated are 10%+ of the runners AND our price is further out on them than on rated ones at the same SP, by more than the
give or take. If not, filling in missing ratings isn't a reason to build grades; the only reason left would be grading better than the Racing Post, which is a much bigger ask."""
from __future__ import annotations

import sqlite3
from collections import defaultdict, deque

import numpy as np

from . import ownlive, ownsp
from .classmark import LOW
from .factors import code
from .formlines import level
from .market2h import give_take

USUAL, LEAST, SHARE = 6, 100, 0.10
HOW = ("won", "beaten under 10 lengths", "beaten 10 to 30", "beaten 30 or more", "finished, distance not given", "didn't finish")
LAST = ("rated", "finished but no rating", "didn't finish", "first run over jumps")
BANDS = (("15lb or more ABOVE its usual", 15, 999), ("8 to 14lb above", 8, 15), ("within 3lb (the yardstick)", -3, 4), ("8 to 14lb below", -14, -7), ("15lb or more BELOW", -999, -14))
OLD = (("1-2 runs before", 1, 3), ("3-5", 3, 6), ("6-15", 6, 16), ("16 or more", 16, 999))


def how(pos, nf, ovr) -> str:
    if nf or pos is None:
        return HOW[5]
    if pos == 1:
        return HOW[0]
    return HOW[4] if ovr is None else HOW[1] if ovr < 10 else HOW[2] if ovr < 30 else HOW[3]


def walk(db) -> tuple[dict, dict, list, list]:
    """One pass through every horse's jumps runs, oldest first: {(year, how): [runs, rated]}, {(race, horse): its last run} for the list's races in 2025, jumps, winners."""
    seen, last, jumps, easy = defaultdict(lambda: [0, 0]), {}, [], []
    horse, old, n, prev, wait, won = None, deque(maxlen=USUAL), 0, LAST[3], None, None
    for h, rid, day, typ, cls, grade, reg, hcap, pos, nf, ovr, rpr, ez in db.execute(
            "SELECT ru.horse_id, ru.race_id, substr(ra.date, 1, 10), ra.type, ra.cls, ra.grade, ra.region, ra.hcap, ru.pos, ru.nf, ru.ovr, ru.rpr, ru.easy FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ru.horse_id IS NOT NULL AND (ra.type LIKE '%hurdle%' OR ra.type LIKE '%chase%') AND ra.region IN ('GB', 'IRE') AND ra.date >= '2014-01-01' ORDER BY ru.horse_id, ra.date, ra.off"):
        if code(str(typ or "")) not in ("H", "C"):
            continue
        if h != horse:
            horse, old, n, prev, wait, won = h, deque(maxlen=USUAL), 0, LAST[3], None, None
        r = float(rpr) if rpr and float(rpr) > 0 else None
        k = seen[(day[:4], how(pos, nf, ovr))]
        k[0] += 1
        k[1] += r is not None
        if hcap and day[:4] == "2025" and (reg == "IRE" or level(cls, grade, str(reg or "").upper()) in LOW):
            last[(rid, h)] = prev
        prev = LAST[0] if r is not None else LAST[2] if nf or pos is None else LAST[1]
        if r is not None:
            if day < "2024-01-01":
                if wait:
                    jumps.append((*wait, r))
                if won:
                    easy.append((won[0], r - won[1], h))
            wait = (h, n, float(np.median(old)), r) if old and day >= "2016-01-01" else None
            won = (bool(ez), r) if pos == 1 and day >= "2016-01-01" else None
            old.append(r)
            n += 1
    return dict(seen), last, jumps, easy


def table_one(seen: dict) -> list[str]:
    years = sorted({y for y, _h in seen if y >= "2016"})
    add = lambda f: np.sum([v for k, v in seen.items() if k[0] >= "2016" and f(k)] or [[0, 0]], axis=0)  # noqa: E731
    say = lambda v: f"{v[1] / v[0]:.0%} rated (n{int(v[0])})" if v[0] else "none"  # noqa: E731
    return ["1. WHO HAS A RATING · every jumps run in Britain and Ireland", "  " + " · ".join(f"{y} {v[1] / max(v[0], 1):.0%}" for y in years for v in [add(lambda k: k[0] == y)]),
            *(f"  {h}: {say(add(lambda k: k[1] == h))}" for h in HOW)]


def cost(last: dict, d: dict) -> tuple[list[str], bool | None]:
    """d has ours, bsp, race, horse for 2025."""
    k = [last.get((r, h)) for r, h in zip(d["race"], d["horse"])]
    ok = np.array([x is not None for x in k]) & (d["bsp"] > 1) & (d["ours"] > 1)
    kind, bsp, race = np.array([x or "" for x in k], object)[ok], d["bsp"][ok], d["race"][ok].astype(str)
    off = np.abs(np.log(d["ours"][ok] / bsp))
    out = [f"\n2. DOES THE GAP COST US · {len(off)} runners in the list's races in 2025, by their last run over jumps"]
    flags = [(x, kind == x) for x in LAST[1:] if (kind == x).sum() >= LEAST]
    out.append(f"  {LAST[0]}: {np.mean(kind == LAST[0]):.0%} of runners · our price is {np.exp(off[kind == LAST[0]].mean()) - 1:.0%} out on average" if (kind == LAST[0]).sum() >= LEAST else f"  {LAST[0]}: too few")
    if (kind == LAST[0]).sum() < LEAST:
        return [*out, "  too few to compare"], None
    lp = np.log(bsp)
    X = np.column_stack([*(f.astype(float) for _x, f in flags), np.ones(len(lp)), lp, lp ** 2, lp ** 3])
    inv = np.linalg.pinv(X.T @ X)
    b = inv @ X.T @ off
    e, i = X * (off - X @ b)[:, None], np.unique(race, return_inverse=True)[1]
    s = np.column_stack([np.bincount(i, c) for c in e.T])
    se, gap = np.sqrt(np.diag(inv @ (s.T @ s) @ inv)), None
    for j, (x, f) in enumerate(flags):
        out.append(f"  {x}: {f.mean():.0%} of runners · {np.exp(off[f].mean()) - 1:.0%} out · {b[j] * 100:+.1f} points against rated ones at the same SP (give or take {2 * se[j] * 100:.1f})")
        if x == LAST[1]:
            gap = bool(f.mean() >= SHARE and b[j] > 2 * se[j])
    few = kind == LAST[1]
    if gap is None:
        out.append(f"  {LAST[1]}: only {few.sum()} of them ({few.mean():.1%})")
        gap = False
    return out, gap


def kept(jumps: list) -> list[str]:
    h, n, usual, r, nxt = (np.array(c, object if i == 0 else float) for i, c in enumerate(zip(*jumps))) if jumps else (np.array([]),) * 5
    out = ["\n3. HOW MUCH OF A JUMP DOES A HORSE KEEP · 2016-23, next rating against its usual"]
    for lab, a, z in OLD:
        on = (n >= a) & (n < z)
        flat = on & (r - usual >= -3) & (r - usual < 4)
        if flat.sum() < LEAST:
            out.append(f"  {lab}: too few")
            continue
        base = (nxt - usual)[flat].mean()
        out.append(f"  {lab} (ran to its usual: {base:+.1f}lb next time, n{int(flat.sum())})")
        for what, lo, hi in BANDS:
            m = on & (r - usual >= lo) & (r - usual < hi)
            if "yardstick" in what:
                continue
            if m.sum() < LEAST:
                out.append(f"     {what}: too few (n{int(m.sum())})")
                continue
            by, more = (r - usual)[m].mean(), (nxt - usual)[m] - base
            out.append(f"     {what}: by {by:+.0f}lb, kept {more.mean():+.1f}lb of it next time = {more.mean() / by:.0%} (give or take {abs(give_take(more, h[m]) / by):.0%}, n{int(m.sum())})")
    return out


def easily(easy: list) -> list[str]:
    e, d, h = (np.array(c, t) for c, t in zip(zip(*easy), (bool, float, object))) if easy else (np.array([], bool),) * 3
    if min(e.sum(), (~e).sum()) < LEAST:
        return ["\n4. EASY WINS: too few"]
    return ["\n4. EASY WINS · next rating against this one", *(f"  {lab}: {d[m].mean():+.1f}lb (give or take {give_take(d[m], h[m]):.1f}, n{int(m.sum())})" for lab, m in (("won easily, by the comment", e), ("other winners", ~e)))]


def run(hist_path: str, base) -> str:
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("PRAGMA temp_store = FILE")
    print("  reading every jumps run", flush=True)
    seen, last, jumps, easy = walk(db)
    db.close()
    if not seen:
        return "No jumps runs on file."
    parts = []
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first="2025-01-01", last="2026-01-01", region=region)
        if len(d["race"]):
            parts.append(dict(race=d["race"], horse=d["horse"], bsp=d["bsp"], ours=ownsp.apply(ownlive.model(hist_path, base, region), d)))
    two, gap = cost(last, {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}) if parts else (["\n2. no handicaps in 2025 on file"], None)
    return "\n".join(["THE COUNT BEFORE BUILDING OUR OWN RUN GRADES · no bets, no bookie prices", "", *table_one(seen), *two, *kept(jumps), *easily(easy),
                      "\nVERDICT (written down before running): " + ("TOO FEW TO SAY" if gap is None else "THERE'S A GAP WORTH FILLING" if gap else "NO GAP WORTH FILLING - missing ratings aren't a reason to build grades")])
