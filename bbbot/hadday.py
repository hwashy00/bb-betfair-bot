"""Harry 29 Dec, going through The Clonmel Kid (7/2 at Southwell, beaten 11 lengths from the front in a poor race; we made it 7.9, it went off 40.8): 'if it was
fancied and didn't do anything that's a massive red flag ... that was the race to win and it was nowhere'. The model reads the same run as two plus points.

Rule L's bets as they are (main bookie 25%+ above our price, 20/1 or shorter, 6pm the night before, jumps season, GB and Ireland), both sorts at the bookie's price:
  RED FLAG   on its last run over jumps it was 5/1 or shorter AND was beaten 10 lengths or more, or didn't finish
  LET OFF    (his words) 'override the 10 lengths if second and that horse that won turns out to be a hot pot': it was second and the winner has won again since
  THE REST   every other bet
The gap is measured like with like on the size of the price and how far the bookie is above ours (laid.flag_gap).

'Scale it for 9 lengths, 8 lengths etc': the same gap is shown for 6, 7, 8, 9, 10, 12, 15 and 20 lengths. To look at. If another number looks better than 10 on
2025, that number gets the one go at 2026, not 10.

JUDGED, written down before running, on 2025, 100+ red-flag bets on each half of the tracks:
  red-flag bets are worth less against SP than the rest like them, on both halves, and overall by more than the give or take
A pass earns a mark on the list with a score of its own; the bets stay as they are. 2026 opens once (BB_FINAL=1), after a pass."""
from __future__ import annotations

import sqlite3
from collections import defaultdict

import numpy as np

from . import ownsp, steam
from .backed import halves
from .bspguess import CAP, MIN_N
from .factors import code
from .laid import flag_gap
from .market2h import give_take
from .snipe import gather

FANCIED, FLOP, SCALE = 6.0, 10.0, (6, 7, 8, 9, 10, 12, 15, 20)


def _chunks(xs, n=500):
    xs = list(xs)
    for k in range(0, len(xs), n):
        yield xs[k:k + n]


def last_runs(db, horses, days) -> dict:
    """For each (horse, day of today's race): its last run over hurdles or fences before that day. Arrays: sp (bookie SP, nan = none), beaten (lengths behind the
    winner; 0 = won, nan = not known), dnf, front (raced up with the pace), second, hot (it was second and the winner has won again before today), has (it had a run)."""
    runs = defaultdict(list)
    for ch in _chunks(set(horses)):
        for h, d, off, typ, pos, nf, ovr, sp, style, rid, crs in db.execute(
                "SELECT ru.horse_id, ra.date, ra.off, ra.type, ru.pos, ru.nf, ru.ovr, ru.sp, ru.style, ra.race_id, ra.course FROM runs ru JOIN races2 ra USING(race_id)"
                f" WHERE ru.horse_id IN ({','.join('?' * len(ch))})", ch):
            if code(str(typ or "")) in ("H", "C"):
                runs[h].append((str(d)[:10], str(off or ""), pos, nf, ovr, sp, style, rid, str(crs or "")))
    for v in runs.values():
        v.sort(key=lambda x: x[:2])
    n = len(horses)
    out = dict(sp=np.full(n, np.nan), beaten=np.full(n, np.nan), dnf=np.zeros(n, bool), front=np.zeros(n, bool), second=np.zeros(n, bool), hot=np.zeros(n, bool), has=np.zeros(n, bool),
               when=np.full(n, "", object), where=np.full(n, "", object), pos=np.full(n, np.nan))
    was, seconds = [None] * n, set()
    for i, (h, day) in enumerate(zip(horses, days)):
        before = [x for x in runs.get(h, ()) if x[0] < str(day)[:10]]
        if not before:
            continue
        d, _off, pos, nf, ovr, sp, style, rid, crs = before[-1]
        out["when"][i], out["where"][i], out["pos"][i] = d, crs, np.nan if pos is None else pos
        out["has"][i], out["dnf"][i] = True, bool(nf) or pos is None
        out["sp"][i] = float(sp) if sp and float(sp) > 1 else np.nan
        out["beaten"][i] = 0.0 if pos == 1 and not nf else float(ovr) if ovr is not None and not out["dnf"][i] else np.nan
        out["front"][i], out["second"][i] = style in ("F", "P"), pos == 2 and not nf
        was[i] = (rid, d)
        if out["second"][i]:
            seconds.add(rid)
    winner = {}
    for ch in _chunks(seconds):
        winner.update(db.execute(f"SELECT race_id, horse_id FROM runs WHERE pos=1 AND (nf IS NULL OR nf=0) AND race_id IN ({','.join('?' * len(ch))})", ch))
    wins = defaultdict(list)
    for ch in _chunks(set(winner.values())):
        for h, d in db.execute(f"SELECT ru.horse_id, ra.date FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.pos=1 AND (ru.nf IS NULL OR ru.nf=0) AND ru.horse_id IN ({','.join('?' * len(ch))})", ch):
            wins[h].append(str(d)[:10])
    for i, w in enumerate(was):
        if w and out["second"][i]:
            out["hot"][i] = any(w[1] < d < str(days[i])[:10] for d in wins.get(winner.get(w[0]), ()))
    return out


def flagged(x: dict, L: dict) -> np.ndarray:
    """Rule L's bets with the red flag."""
    fancied = np.nan_to_num(L["sp"], nan=99.0) <= FANCIED
    return ~np.isnan(x["main"]) & fancied & (L["dnf"] | (np.nan_to_num(L["beaten"], nan=-1.0) >= FLOP)) & ~L["hot"]


def show(db, x: dict, L: dict, n: int = 25, seed: int = 29) -> str:
    """Harry 29 Dec, 'hard to believe': some of the red-flag bets themselves, picked at random, to look up and check by eye."""
    from datetime import date
    red = np.flatnonzero(flagged(x, L))
    if not len(red):
        return "No red-flag bets."
    worth = lambda i: min(x["main"][i] / x["bsp"][i], CAP) - 1  # noqa: E731
    pick = sorted(np.random.default_rng(seed).choice(red, min(n, len(red)), replace=False), key=lambda i: str(x["day"][i]))
    day = lambda d: f"{date.fromisoformat(str(d)[:10]):%d %b %Y}".lstrip("0")  # noqa: E731
    out = [f"{len(pick)} OF THE {len(red)} RED-FLAG BETS, picked at random (not the best or the worst)", ""]
    for i in pick:
        got = db.execute("SELECT horse, pos, nf FROM runs WHERE race_id=? AND horse_id=?", (x["race"][i], x["horse"][i])).fetchone() or ("?", None, 0)
        end = "WON" if got[1] == 1 and not got[2] else "didn't finish" if got[2] or got[1] is None else f"finished {got[1]}"
        last = "didn't finish" if L["dnf"][i] else f"beaten {L['beaten'][i]:g} lengths" + (f", finished {int(L['pos'][i])}" if L["pos"][i] == L["pos"][i] else "")
        out += [f"{day(x['day'][i])} {x['course'][i]} - {got[0]}",
                f"  last run: {day(L['when'][i])} {L['where'][i]}, SP {L['sp'][i]:g}, {last}",
                f"  took {x['main'][i]:g} · Betfair SP {x['bsp'][i]:.1f} · {worth(i):+.0%} · {end}"]
    w = np.array([worth(i) for i in pick])
    out += ["", f"these {len(pick)}: worth {w.mean():+.1%} against SP, {int((w > 0).sum())} went off shorter · all {len(red)}: {np.mean([worth(i) for i in red]):+.1%}",
            "SP last time is the bookies' SP as a decimal: 4.5 is 7/2. The price taken is the best main bookie at 6pm the night before."]
    return "\n".join(out)


BANDS = ((-9, -.5, "drifted to more than double"), (-.5, -.25, "drifted 25-50%"), (-.25, -.10, "drifted 10-25%"), (-.10, 0, "drifted under 10%"), (0, .0001, "the same"),
         (.0001, .10, "shortened under 10%"), (.10, .25, "shortened 10-25%"), (.25, .50, "shortened 25-50%"), (.50, 1.0, "shortened 50-100%"), (1.0, 9, "we took double the SP or more"))


def spread(db, x: dict, L: dict, top: int = 10) -> str:
    """Harry 29 Dec: a random 25 of the red-flag bets came out at +2.6% against +19.3% for all 202. How much of an average rests on a few big movers?
    Bands are by price taken / SP - 1 ('drifted 25-50%' = the SP was that much bigger than we took, measured on our price)."""
    from datetime import date
    bet = ~np.isnan(x["main"])
    w = np.minimum(x["main"] / x["bsp"], CAP) - 1
    out = ["HOW THE BETS ARE SPREAD: is the average a few big movers? · rule L at the main bookies, 6pm the night before, 2025 season"]
    for lab, m in (("ALL RULE L'S BETS", bet), ("THE RED-FLAG BETS (fancied last time and flopped)", flagged(x, L))):
        v = np.sort(w[m])
        n = len(v)
        if n < 30:
            out.append(f"\n{lab}: too few (n{n})")
            continue
        k5 = max(1, round(n * 0.05))
        out += [f"\n{lab}: {n} bets · average {v.mean():+.1%} · the middle bet {np.median(v):+.1%} · went off shorter {(v > 0).mean():.0%}"]
        for lo, hi, name in BANDS:
            q = (v >= lo) & (v < hi)
            if q.any():
                out.append(f"  {name}: {int(q.sum())} ({q.mean():.0%})")
        out += [f"  without the {top} biggest shorteners: {v[:-top].mean():+.1%}", f"  without the best 5% ({k5} bets): {v[:-k5].mean():+.1%}",
                f"  without the best 5% and the worst 5%: {v[k5:-k5].mean():+.1%}",
                f"  took 3 times the SP or more (counted as 3 times): {int((x['main'][m] >= CAP * x['bsp'][m]).sum())}",
                f"  the {top} biggest shorteners are {top / n:.1%} of the bets and {v[-top:].sum() / v.sum():.0%} of the total gain" if v.sum() > 0 else "  no gain in total"]
    best = sorted(np.flatnonzero(bet), key=lambda i: -w[i])[:top]
    out.append(f"\nTHE {top} BIGGEST SHORTENERS OF ALL (to look up)")
    for i in best:
        got = db.execute("SELECT horse, pos, nf FROM runs WHERE race_id=? AND horse_id=?", (x["race"][i], x["horse"][i])).fetchone() or ("?", None, 0)
        end = "WON" if got[1] == 1 and not got[2] else "didn't finish" if got[2] or got[1] is None else f"finished {got[1]}"
        out.append(f"  {date.fromisoformat(str(x['day'][i])[:10]):%d %b} {x['course'][i]} - {got[0]}: took {x['main'][i]:g}, SP {x['bsp'][i]:.1f} · {end}")
    return "\n".join(out)


def report(x: dict, L: dict, what: str) -> str:
    bet = ~np.isnan(x["main"])
    x, L = {k: v[bet] for k, v in x.items()}, {k: v[bet] for k, v in L.items()}
    held, race, p, sp = halves(x["course"]), x["race"], x["main"], x["bsp"]
    v, over = np.minimum(p / sp, CAP) - 1, p / x["ours"]
    fancied = np.nan_to_num(L["sp"], nan=99.0) <= FANCIED
    flop = lambda th: L["dnf"] | (np.nan_to_num(L["beaten"], nan=-1.0) >= th)  # noqa: E731
    off = fancied & flop(FLOP) & L["hot"]
    red = fancied & flop(FLOP) & ~L["hot"]
    every = np.ones(len(p), bool)

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda q: f"{v[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab} (n{int(m.sum())}): worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}; test {h(m & ~held)}, held-back {h(m & held)})"
                f" · went off shorter {(sp[m] < p[m]).mean():.0%} · {int(x['won'][m].sum())} won v {(1 / sp[m]).sum():.1f} expected")

    def gap(m, h=every):
        if min((m & h).sum(), (~m & h).sum()) < 30:
            return np.nan, np.nan
        return flag_gap(v[h], m[h], p[h], over[h], race[h])
    out = [f"FANCIED LAST TIME AND FLOPPED: A RED FLAG? · rule L's bets at the main bookies, 6pm the night before, {what} · {len(p)} bets, {L['has'].mean():.0%} with a last run on file, "
           f"{fancied.mean():.0%} were 5/1 or shorter last time",
           "\nJUDGED", row("RED FLAG: 5/1 or shorter last time, beaten 10+ lengths or didn't finish", red), row("THE REST", ~red)]
    res = []
    for lab, h in (("test tracks", ~held), ("held-back tracks", held), ("both", every)):
        g = gap(red, h)
        res.append((int((red & h).sum()), *g))
        out.append(f"  like with like, {lab}: " + (f"a red flag changes the worth by {g[0]:+.1%} (give or take {g[1]:.1%})" if g[0] == g[0] else "too few"))
    out.append(f"  let off, second to a horse that has won since: {int(off.sum())} bets" + (f", worth {v[off].mean():+.1%}" if off.sum() >= 5 else ""))
    out.append("\nTO LOOK AT ONLY\n THE SCALE: 5/1 or shorter last time and beaten at least this far (or didn't finish), like with like against the rest")
    for th in SCALE:
        m = fancied & flop(th) & ~L["hot"]
        g = gap(m)
        out.append(f"  {th}+ lengths (n{int(m.sum())}): " + (f"{g[0]:+.1%} (give or take {g[1]:.1%}) · plain worth {v[m].mean():+.1%}" if g[0] == g[0] else "too few"))
    b = np.nan_to_num(L["beaten"], nan=-1.0)
    out.append(" BY HOW FAR IT WAS BEATEN, 5/1 or shorter last time")
    for lab, m in (("won", b == 0), ("beaten under 4 lengths", (b > 0) & (b < 4)), ("4 to 8", (b >= 4) & (b < 8)), ("8 to 12", (b >= 8) & (b < 12)), ("12 to 20", (b >= 12) & (b < 20)),
                   ("20 or more", (b >= 20) & ~L["dnf"]), ("didn't finish", L["dnf"])):
        out.append(row(lab, fancied & m & L["has"]))
    out.append(" IS IT THE BEING FANCIED THAT MATTERS?")
    out += [row("5/1 or shorter last time, ran all right", fancied & ~flop(FLOP)), row("bigger than 5/1 last time, flopped", ~fancied & L["has"] & flop(FLOP)),
            row("bigger than 5/1 last time, ran all right", ~fancied & L["has"] & ~flop(FLOP)), " THE RED FLAG, SPLIT",
            row("raced up with the pace that day", red & L["front"]), row("held up or in midfield", red & ~L["front"]),
            row("our price under 10.0", red & (p < 10)), row("10.0 and up", red & (p >= 10))]
    out.append("\nJUDGED:")
    if min(r[0] for r in res[:2]) < MIN_N:
        return "\n".join(out + [f"  TOO FEW TO JUDGE ({res[0][0]} and {res[1][0]} red-flag bets on the two halves; {MIN_N} needed on each)"])
    good = res[0][1] < 0 and res[1][1] < 0 and res[2][1] < -res[2][2]
    return "\n".join(out + [f"  fancied last time and flopped is a red flag: {'PASSED' if good else 'FAILED'}"])


def run(hist_path: str, base, listing: bool = False, spreads: bool = False) -> str:
    y = 2026 if steam.FINAL else 2025
    x = gather(hist_path, base, y)
    if not len(x["race"]):
        return "No runners found."
    db = sqlite3.connect(hist_path, timeout=60)
    L = last_runs(db, list(x["horse"]), list(x["day"]))
    if (listing or spreads) and not steam.FINAL:                       # 2025 only: a list of 2026's bets would be a look at the locked year
        txt = spread(db, x, L) if spreads else show(db, x, L)
        db.close()
        return txt
    db.close()
    return (ownsp.opened(hist_path, "--hadday") + "\n" if steam.FINAL else "") + report(x, L, f"{y} season, GB and Ireland")
