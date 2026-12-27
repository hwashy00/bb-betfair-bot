"""Harry 27 Dec, reading the 1:10 Kempton: 'we just need to see if a horse has got the ability - if it beat a horse a year ago who's been a hotpot then it can
deffo win the race, it's just if it's getting back to fitness'. Klycot: 3rd to a horse that then won a Grade 1, nothing since, same mark.

FORGOTTEN FORM. Jumps handicaps, the bookies' 6pm price against Betfair SP. All of these, from results before the day of the race only:
  1 ABILITY    in the last year, but NOT last time out over jumps, it beat or finished within 6 lengths of a horse that has WON since. That horse's best
               Racing Post rating since, less a pound a length it beat ours by, is 10lb+ above our horse's mark today (nothing added if ours beat it)
  2 FORGOTTEN  it has run over jumps since that day and hasn't won
  3 MARK       no higher today than it was on that day (if it had one)
  4 FIT        ran in the last 60 days
Rule L already sees who its LAST race worked out for and its own best ratings. It has never seen what the horses it ran close to further back did next.

JUDGED, written down before running, on GB 2025, best price at 6pm, 20/1 or shorter:
  A. DOES IT SPOT THE ONES THAT GET BACKED? They shorten more than other horses at the same price, on both halves of the tracks (100+ on each), and
     overall by more than the give or take.
  B. IS IT A BET BY ITSELF? Worth over 0 against SP by more than the give or take on both halves, 100+ on each.
Then IRELAND 2025 has to agree (the same thing above 0). A pass on A alone only makes it a reason for the price; rule L's bets stay as they are.
2026 is opened once (BB_FINAL=1), only after a pass.

RESULT 2025: A passed in GB (+10.6%) and Ireland (+11.0%), B failed (+0.3%, -9.7%). But it never looked at horses beaten since WITHOUT the ability.
WHY (--forgottenwhy, 27 Dec, written down before running; a check on the 2025 pass, 2026 not opened): is it the good old form, or are the bookies just
too big on anything out of form? Same conditions 2, 3 and 4 for both; one lot has the ability (1), the other hasn't.
  JUDGED: the ones with it shorten more than the ones without, against others at the same price, on both halves of the GB tracks (100+ of each on each)
  and overall by more than the give or take. Then Ireland has to agree (above 0)."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from . import bspguess, ownlive, ownsp, patterns, steam
from .backed import halves
from .bspguess import MAXP, MIN_N, value
from .factors import code
from .market2h import give_take

YEAR, NEAR, CLEAR, FIT = 365, 6.0, 10.0, 60


def careers(db, first: str, last: str) -> tuple[dict, dict]:
    """({horse: [(day, race, won, finished, lengths behind the winner, rating, mark)] oldest first}, {race: [horses]}) - jumps and bumpers."""
    runs, field = defaultdict(list), defaultdict(list)
    for d, typ, rid, h, pos, nf, ovr, rpr, mark in db.execute(
            "SELECT ra.date, ra.type, ra.race_id, ru.horse_id, ru.pos, ru.nf, ru.ovr, ru.rpr, ru.rating FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= ? AND ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id", (first, last)):
        if code(str(typ or "")) not in ("H", "C", "B"):
            continue
        done = not nf and pos is not None
        won = done and pos == 1
        runs[h].append((str(d)[:10], rid, won, done, 0.0 if won else ovr, rpr, mark))
        field[rid].append(h)
    return runs, field


def ability(horse: str, day: str, mark, runs: dict, field: dict) -> tuple[float, bool, bool]:
    """(best figure through a horse it ran close to, less today's mark; no win since; mark no higher) for its best such run, nan if there isn't one.
    Runs that pass 2 and 3 come first, so a better one it has won since doesn't hide them."""
    since = (date.fromisoformat(day) - timedelta(days=YEAR)).isoformat()
    past = [r for r in runs.get(horse, ()) if r[0] < day]
    best = (np.nan, False, False)
    key = lambda b: (b[1] and b[2] and b[0] >= CLEAR, b[0])  # noqa: E731
    if not mark or mark != mark:
        return best
    for i, (d, rid, _won, done, btn, _rpr, then) in enumerate(past[:-1]):   # never its last race
        if d < since or not done or btn is None:
            continue
        top = np.nan
        for o in field.get(rid, ()):
            if o == horse:
                continue
            seq = runs[o]
            there = next((x for x in seq if x[1] == rid), None)
            if not there or not there[3] or there[4] is None or btn - there[4] > NEAR:
                continue
            after = [x for x in seq if d < x[0] < day]
            if any(x[2] for x in after):
                got = max((x[5] for x in after if x[5]), default=None)
                if got:
                    top = np.nanmax([top, got - max(btn - there[4], 0.0)])
        if top == top:
            b = (float(top - mark), not any(r[2] for r in past[i + 1:]), not then or mark <= then)
            if best[0] != best[0] or key(b) > key(best):
                best = b
    return best


def report(b: dict, A_: np.ndarray, forgot: np.ndarray, low: np.ndarray, fit: np.ndarray, own: np.ndarray, ours: np.ndarray, where: str) -> tuple:
    """(text, A, B, how much more they shorten, worth). None = too few to judge."""
    x, _ok = patterns.moved(b)
    held, race, best, bsp = halves(b["course"]), b["race"], b["best"], b["bsp"]
    ok, v = best <= MAXP, value(best, bsp)
    able = np.nan_to_num(A_, nan=-99) >= CLEAR
    J = able & forgot & low & fit

    def row(lab, m):
        m = m & ok
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda y, q: f"{y[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab} (n{int(m.sum())})\n     worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}; test {h(v, m & ~held)}, held-back {h(v, m & held)})"
                f" · v same-priced horses {x[m].mean():+.1%} (give or take {give_take(x[m], race[m]):.1%}) · went off shorter {(bsp[m] < best[m]).mean():.0%}"
                f" · {int(b['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected")
    L = ~np.isnan(ours) & (best >= ownsp.EDGE * np.nan_to_num(ours, nan=1e9))
    txt = [f"{where}: {len(set(race))} races, {len(bsp)} horses with every price", row("EVERY HORSE", ok), row("FORGOTTEN FORM (judged)", J),
           "  TO LOOK AT ONLY", row("  same, but NOT fit: 60+ days off", able & forgot & low & ~fit), row("  fit and able, but has won since", able & ~forgot & fit),
           row("  forgotten form its own ratings don't show", J & (np.nan_to_num(own, nan=-99) < A_)), row("  rule L's bets with forgotten form", L & J), row("  rule L's bets without", L & ~J)]
    A, B, pa, pb = [], [], [], []
    for h in (~held, held):
        m = J & ok & h
        A.append(None if m.sum() < MIN_N else bool(x[m].mean() > 0))
        B.append(None if m.sum() < MIN_N else bool(v[m].mean() > give_take(v[m], race[m])))
        pa.append(f"{x[m].mean():+.1%}" if m.any() else "none")
        pb.append(f"{v[m].mean():+.1%}" if m.any() else "none")
    m = J & ok
    more, worth = (float(x[m].mean()), float(v[m].mean())) if m.sum() >= 30 else (np.nan, np.nan)
    A = None if None in A else bool(all(A) and more > give_take(x[m], race[m]))
    B = None if None in B else all(B)
    say = lambda r: "TOO FEW" if r is None else "YES" if r else "NO"  # noqa: E731
    txt += [f"  A. spots the ones that get backed? {say(A)} · more than same-priced horses: test {pa[0]} · held-back {pa[1]}", f"  B. a bet by itself? {say(B)} · test {pb[0]} · held-back {pb[1]}"]
    return "\n".join(txt), A, B, more, worth


def out_of_form(horse: str, day: str, mark, runs: dict, field: dict) -> tuple[bool, bool]:
    """(passes 2 and 3 on some finished run in the last year that wasn't its last; ran close to somebody that day but none of them has won since)"""
    since = (date.fromisoformat(day) - timedelta(days=YEAR)).isoformat()
    past = [r for r in runs.get(horse, ()) if r[0] < day]
    pool = cold = False
    if not mark or mark != mark:
        return False, False
    for i, (d, rid, _won, done, btn, _rpr, then) in enumerate(past[:-1]):
        if d < since or not done or btn is None or any(r[2] for r in past[i + 1:]) or (then and mark > then):
            continue
        pool = True
        close = []
        for o in field.get(rid, ()):
            there = next((x for x in runs[o] if x[1] == rid), None) if o != horse else None
            if there and there[3] and there[4] is not None and btn - there[4] <= NEAR:
                close.append(any(x[2] for x in runs[o] if d < x[0] < day))
        cold |= bool(close) and not any(close)
    return pool, cold


def why(b: dict, J: np.ndarray, pool: np.ndarray, cold: np.ndarray, ours: np.ndarray, where: str) -> tuple:
    """(text, YES/NO/None = too few, how much more the ones with the ability shorten). J is always part of the pool."""
    x, _ok = patterns.moved(b)
    held, race, best, bsp = halves(b["course"]), b["race"], b["best"], b["bsp"]
    ok, v = best <= MAXP, value(best, bsp)
    has, not_ = J & ok, pool & ~J & ok
    L = ~np.isnan(ours) & (best >= ownsp.EDGE * np.nan_to_num(ours, nan=1e9))

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab} (n{int(m.sum())})\n     v same-priced horses {x[m].mean():+.1%} (give or take {give_take(x[m], race[m]):.1%}) · went off shorter {(bsp[m] < best[m]).mean():.0%}"
                f" · worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}) · middle price {np.median(best[m]):.1f} · {int(b['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected")
    gaps, few = [], False
    for h in (~held, held, np.ones(len(x), bool)):
        p, q = has & h, not_ & h
        few |= min(p.sum(), q.sum()) < MIN_N
        gaps.append((float(x[p].mean() - x[q].mean()), float(np.hypot(give_take(x[p], race[p]), give_take(x[q], race[q])))) if min(p.sum(), q.sum()) >= 30 else (np.nan, np.nan))
    yes = None if few else bool(min(g for g, _s in gaps[:2]) > 0 and gaps[2][0] > gaps[2][1])
    say = "TOO FEW" if yes is None else "YES" if yes else "NO"
    txt = [where, row("HORSE 1: out of form, WITH the good old form", has), row("HORSE 2: out of form, WITHOUT it", not_),
           f"  Horse 1 shortens more? {say} · by: test {gaps[0][0]:+.1%} · held-back {gaps[1][0]:+.1%} · both {gaps[2][0]:+.1%} (give or take {gaps[2][1]:.1%})",
           "  TO LOOK AT ONLY", row("  Horse 2, ran close to one but none of them has won since", not_ & cold), row("  rule L's bets, Horse 1", has & L), row("  rule L's bets, Horse 2", not_ & L)]
    return "\n".join(txt), yes, gaps[2][0]


def run_why(hist_path: str, base) -> str:
    return run(hist_path, base, check=True)


def run(hist_path: str, base, check: bool = False) -> str:
    y = 2025 if check else 2026 if steam.FINAL else 2025
    lo, hi = f"{y}-01-01", f"{y + 1}-01-01"
    print("  every jumps run and what each horse did next", flush=True)
    db = sqlite3.connect(hist_path, timeout=120)
    runs, field = careers(db, f"{y - 1}-01-01", hi)
    db.close()
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    now = {(r, h): (str(d)[:10], m, off) for r, h, d, m, off in f.execute("SELECT race_id, horse_id, date, rating, days_off FROM features WHERE hcap=1 AND code IN ('H','C')"
                                                                          " AND date >= ? AND date < ?", (lo, hi))}
    f.close()
    out, res = [], []
    for region, where in (("GB", f"GB HANDICAPS {y}"), ("IRE", f"IRISH HANDICAPS {y}")):
        d = ownsp.table(hist_path, base, first=lo, last=hi, region=region)
        at = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        print(f"  the bookies' prices, {region} {y}", flush=True)
        b = bspguess.load(hist_path, base, y, region=region)[0]
        if not b or len(b["bsp"]) < 200:
            out.append(f"{where}: not enough night-before prices")
            res.append((None, np.nan) if check else (None, None, np.nan, np.nan))
            continue
        keys = list(zip(b["race"], b["horse"]))
        got, fit, own = [], [], []
        for k in keys:
            day, mark, off = now.get(k, (lo, None, None))
            got.append(ability(k[1], day, mark, runs, field))
            fit.append(off is not None and off <= FIT)
            mine = [r[5] for r in runs.get(k[1], ()) if r[0] < day and r[5]][-6:]
            own.append(max(mine) - mark if mine and mark else np.nan)
        if check:
            pl = [out_of_form(k[1], now.get(k, (lo, None, None))[0], now.get(k, (lo, None, None))[1], runs, field) for k in keys]
            J = np.array([np.nan_to_num(g[0], nan=-99) >= CLEAR and g[1] and g[2] for g in got], bool) & np.array(fit, bool)
            t, *r = why(b, J, np.array([p for p, _c in pl], bool) & np.array(fit, bool), np.array([c for _p, c in pl], bool),
                        np.array([at.get(k, np.nan) for k in keys], float), where)
            out.append(t)
            res.append(tuple(r))
            continue
        t, *r = report(b, np.array([g[0] for g in got], float), np.array([g[1] for g in got], bool), np.array([g[2] for g in got], bool), np.array(fit, bool),
                       np.array(own, float), np.array([at.get(k, np.nan) for k in keys], float), where)
        out.append(t)
        res.append(tuple(r))

    if check:
        g, ire = res[0][0], res[1][1]
        return "\n\n".join(out + ["JUDGED: is it the good old form that gets them backed? " + ("TOO FEW" if g is None else "NO, being out of form does it" if not g else "YES IN GB, " + (
            "but too few in Ireland to say" if ire != ire else "AND IRELAND AGREES" if ire > 0 else "but Ireland doesn't back it up"))])

    def fin(i):
        g, ire = res[0][i], res[1][i + 2]
        if not g:
            return "TOO FEW" if g is None else "NO"
        return "PASSED IN GB, " + ("but too few in Ireland to say" if ire != ire else "AND IRELAND AGREES" if ire > 0 else "but Ireland doesn't back it up")
    out.append(f"JUDGED:\n  A. spots the ones that get backed? {fin(0)}\n  B. a bet by itself? {fin(1)}")
    return (ownsp.opened(hist_path, "--forgotten") + "\n" if steam.FINAL else "") + "\n\n".join(out)
