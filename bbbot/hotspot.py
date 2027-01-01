"""Harry 1 Jan 2027: 'there has to be something there.' rules --samespot (2025, to look at only): a hot run in the last year, not last time and not won since, with that run's type of track and
ground back tomorrow, was worth 9.5% more than others at the same price (give or take 3.0) on 1,022 horses whose runs since had no excuse, and 9.7% on the 124 that had one. So the excuse goes.

HOT FORM IN ITS CONDITIONS, fixed here as that run had it: jumps handicaps in Britain and Ireland, jumps season, best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, Rule 4 off, v SP.
  a run over hurdles or fences in the last year, not its last, won or beaten 8 lengths or less, no win since, at the same type of track and on the same ground as tomorrow, ran in the last 90 days
  HOT  a horse that finished in front of it that day, or within 5 lengths behind, has won over jumps since          NOT HOT  it has a run like that, but nobody has

It was picked because it looked good, so 2025 can't prove it. Two checks on 2025 before 2026 is used up, written down before running, 100+ on each half of the tracks:
  1 IS IT THE HOT RACE?  the hot ones beat the not hot ones, on both halves and overall by more than the give or take. If not, it's just horses getting back to conditions they like
  2 IS IT NEW?           the hot ones that AREN'T already good old form (the fire mark: forgotten.py) still beat others at the same price, on both halves and by more than the give or take
2026 opens ONCE (BB_FINAL=1), only if BOTH pass, and there it has to beat others at the same price, on both halves and by more than the give or take, with the same two checks shown.
Even then it's a mark on rule L's list, not a bet by itself."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import forgotten
from .backed import halves
from .bspguess import CAP
from .crossbar import LEAST, days, like, priced
from .market2h import give_take
from .samespot import YEAR, Form

FAR, OFF, OLD = 8.0, 90, 90


def look(horse: str, race: str, day: str, f: Form) -> dict:
    """kind: 'hot', 'not' (a good run in tomorrow's conditions, nobody's won since), 'other' (its only hot runs were in different conditions), '' (none of them). old: that run was 90+ days ago."""
    out = dict(kind="", old=False)
    every, want = [x for x in f.runs.get(horse, ()) if x[0] < day], f.tomorrow.get(race, ("?", "?"))
    if not every or "?" in want or days(every[-1][0], day) > OFF:
        return out
    past, rank = [x for x in every if x[2]], {"": 0, "other": 1, "not": 2, "hot": 3}
    for i, x in enumerate(past[:-1]):
        if days(x[0], day) > YEAR or x[3] is None or x[4] is None or x[4] > FAR or any(s[3] == 1 for s in past[i + 1:]):
            continue
        hot = f.hot(horse, x, day) > 0
        k = ("hot" if hot else "not") if (x[5], x[6]) == want else "other" if hot else ""
        if rank[k] > rank[out["kind"]] or (k and k == out["kind"]):
            out = dict(kind=k, old=days(x[0], day) >= OLD)
    return out


def fires(rows: list[dict], hist_path: str, base, year: int) -> list[bool]:
    """Which of them are already good old form, exactly as forgotten.py has it."""
    db = sqlite3.connect(hist_path, timeout=120)
    runs, field = forgotten.careers(db, f"{year - 1}-01-01", f"{year + 1}-01-01")
    db.close()
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    now = {(r, h): (m, off) for r, h, m, off in f.execute("SELECT race_id, horse_id, rating, days_off FROM features WHERE hcap=1 AND code IN ('H','C') AND date >= ? AND date < ?", (f"{year}-01-01", f"{year + 1}-01-01"))}
    f.close()
    out = []
    for r in rows:
        mark, off = now.get((r["race"], r["horse"]), (None, None))
        up, forgot, low = forgotten.ability(r["horse"], r["day"], mark, runs, field) if off is not None and off <= forgotten.FIT else (np.nan, False, False)
        out.append(bool(up == up and up >= forgotten.CLEAR and forgot and low))
    return out


def columns(rows: list[dict], f: Form, fire: list[bool]) -> dict:
    got = [r | look(r["horse"], r["race"], r["day"], f) | dict(fire=a) for r, a in zip(rows, fire)]
    num, yes = ("took", "paid", "bsp", "cut"), ("ire", "low", "won", "lost", "old", "fire")
    return {k: np.array([r[k] for r in got], float if k in num else bool if k in yes else object) for k in got[0]} if got else {}


def gap(v, flags: list, x: dict, m=None) -> tuple[float, float]:
    """How much more the first lot is worth than the second (or than everyone else) at the same price, and the give or take."""
    b, c = like(v, flags, x, np.ones(len(v), bool) if m is None else m)
    return (float(b[0]), 2 * float(c[0, 0] ** 0.5)) if len(flags) == 1 else (float(b[0] - b[1]), 2 * float((c[0, 0] + c[1, 1] - 2 * c[0, 1]) ** 0.5))


def check(v, flags: list, x: dict) -> tuple[str, str]:
    """(YES / NO / TOO FEW, the numbers behind it)."""
    held = halves(x["course"])
    k = [min(int((f & h).sum()) for f in flags) for h in (~held, held)]
    if min(k) < LEAST:
        return "TOO FEW", f"{k[0]} and {k[1]}, {LEAST} needed on each half"
    (d, g), t, u = gap(v, flags, x), gap(v, flags, x, ~held)[0], gap(v, flags, x, held)[0]
    return ("YES" if d > g and min(t, u) > 0 else "NO"), f"{d:+.1%} (give or take {g:.1%}) · test tracks {t:+.1%} · held-back tracks {u:+.1%}"


def report(x: dict, year: int) -> str:
    v, every = np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.ones(len(x["race"]), bool)
    got, hot, cold, fire = np.where(x["won"], x["paid"] - 1, -1.0), x["kind"] == "hot", x["kind"] == "not", x["fire"]

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        more = "" if m.sum() == len(m) else " · against others at the same price {:+.1%} (give or take {:.1%})".format(*gap(v, [m], x))
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}{more}")
    out = [f"HOT FORM IN ITS CONDITIONS · jumps handicaps, Britain and Ireland, {year}, best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, as paid with Rule 4 off" + ("" if year == 2026 else " · 2026 still shut"), "",
           row("every horse", every), row("HOT: a good run in tomorrow's conditions, and somebody's won since", hot), row("NOT HOT: a good run in tomorrow's conditions, nobody's won since", cold),
           row("hot, but only in different conditions", x["kind"] == "other"), f"\nTHE FIRE MARK: {int((hot & fire).sum())} of the {int(hot.sum())} hot ones have it already",
           row("hot and fire", hot & fire), row("hot, NOT fire", hot & ~fire), row("fire, not hot in these conditions", fire & ~hot)]
    (a, s), (b, t), (c, u) = check(v, [hot], x), check(v, [hot, cold], x), check(v, [hot & ~fire], x)
    out += ["\nTO LOOK AT ONLY", row("  hot, that run 90+ days ago", hot & x["old"]), row("  not hot, that run 90+ days ago (plenty of time for one to win)", cold & x["old"]), row("  hot, Britain", hot & ~x["ire"]), row("  hot, Ireland", hot & x["ire"]),
            row("  hot, Britain, Class 4 and 5", hot & x["low"] & ~x["ire"]), "\nWRITTEN DOWN BEFORE RUNNING",
            f"  {'JUDGED' if year == 2026 else 'seen already, proves nothing'}: beats others at the same price? {a}: {s}", f"  1 is it the hot race? {b}: {t}", f"  2 is it new, not just the fire mark? {c}: {u}"]
    if year == 2026:
        say = "PASSED - a mark on rule L's list, judged live at 100" if a == "YES" else "TOO FEW TO JUDGE" if a == "TOO FEW" else "FAILED - hot form in its conditions is done with"
    else:
        say = "BOTH PASS - next, 2026, once" if b == c == "YES" else "NOT BOTH - 2026 stays shut"
    return "\n".join(out + [f"\nVERDICT: {say}"])


def run(hist_path: str, base, final: bool = False) -> str:
    year = 2026 if final else 2025
    rows = priced(hist_path, base, year)
    if not rows:
        return "Not enough night-before prices."
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("PRAGMA temp_store = FILE")
    f = Form(db, rows)
    db.close()
    fire = fires(rows, hist_path, base, year)
    t = report(columns(rows, f, fire), year)
    if final:
        from .ownsp import opened
        t = opened(hist_path, "--hotspot") + "\n" + t
    return t
