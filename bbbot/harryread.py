"""Harry 23 Dec: 'see if we can test a model with how I done it' - his read of the 1:40 Aintree (26 Dec 2026) as points.

Set the race up FIRST (track, pace, field size), then ask which horses fit. The points were fixed before any result was
looked at and are never fitted. GB handicap hurdles, Class 2 to 4, 2024-25 (running styles only exist from 2024); 2026 locked.

  1 SET-UP   -2 to +2: does its usual running style suit this pace at this track (GRID)? In a field of 8 or fewer a minus
             for coming from behind is one smaller (Harry: 'there ain't many runners to pass')
  2 TRIP     +1 has won within 1.5f of today's trip · -1 has had 3+ goes at it and never placed
  3 GROUND   +1 has placed on today's ground over jumps
    TRACK    +1 has run well (won, or beaten 5L or less) at this type of track · -1 has had 3+ goes and never has
  4 FITNESS  +1 beaten less far each run since its last break, or an excuse for a poor last run (first run back after 60+ days,
             or 3f+ away from today's trip) · -1 back off 150+ days with only poor runs after breaks before
  5 WHO IT BEAT  +1 beaten 10L or less last time in a race whose first three have won since · -1 won a race where 2+ of them have
             run since and none has won
  6 PROVEN   +1 has won a handicap off today's mark or higher
  7 MARKED DOWN  -1 won last time · another -1 if today is a better class
Not in it, because the computer can't see them: trainer intent, and how a race looked on the replay.

JUDGED at Betfair SP: profit on both halves of the tracks (100+ bets on each) AND, both together, winners further from what
SP expected than luck gives 1 time in 20:
  A  the clear top scorer in the race (20/1 or shorter 30 min out): more winners than SP says
  B  LAY the favourite when the race doesn't suit how it runs (set-up points below 0): fewer winners than SP says"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import date

import numpy as np

from . import steam
from .courses import _clean
from .courses import group as _group
from .factors import code
from .featuretable import going5

COMM = 0.02
MIN_N = 100
NUM = {"F": 1, "P": 2, "M": 3, "H": 4}
#                sharp track: leader / prominent / midfield / held up       not sharp
GRID = {"weak": ({"F": 2, "P": 2, "M": -1, "H": -2}, {"F": 1, "P": 1, "M": 0, "H": -1}),
        "lone leader": ({"F": 2, "P": 1, "M": -1, "H": -2}, {"F": 1, "P": 1, "M": 0, "H": -1}),
        "strong": ({"F": -1, "P": 1, "M": 1, "H": 0}, {"F": -1, "P": 0, "M": 1, "H": 1})}
STEPS = ("set-up", "trip", "ground", "track", "fitness", "who it beat", "proven", "marked down")


def kind(course: str) -> str:
    """sharp / galloping / stiff. Aintree hurdles are on the sharp Mildmay course, not the National one."""
    c = _clean(str(course or ""))
    return "sharp" if c == "Aintree" else _group(c, "Hurdle")


def style(runs: list) -> str | None:
    """Usual style. A leader led in 2+ of its last 6 known runs; otherwise the average of its LAST THREE known (Harry)."""
    s = [r["style"] for r in runs if r.get("style") in NUM][:6]
    if len(s) < 2:
        return None
    if s.count("F") >= 2:
        return "F"
    a = sum(NUM[x] for x in s[:3]) / len(s[:3])
    return "P" if a <= 2.3 else "M" if a < 3.3 else "H"


def pace(styles: list) -> str | None:
    """None when fewer than 7 in 10 of the runners have a known style."""
    if not styles or sum(x is not None for x in styles) < 0.7 * len(styles):
        return None
    n = styles.count("F")
    return "weak" if n == 0 else "lone leader" if n == 1 else "strong"


def _beaten(r) -> float:
    return 99.0 if r["pos"] is None else 0.0 if r["pos"] == 1 else r["btn"] if r["btn"] is not None else 99.0


def points(h: dict, race: dict, pc: str) -> list:
    """h: rating, hot_w, hot_n, runs (jumps, newest first: day, course, dist, going, cls, hcap, pos, btn, style, rating)."""
    R, st = h["runs"], style(h["runs"])
    p = [0] * len(STEPS)
    if st:
        p[0] = GRID[pc][0 if race["kind"] == "sharp" else 1][st]
        if race["field"] <= 8 and p[0] < 0 and st in ("M", "H"):
            p[0] += 1
    if not R:
        return p
    placed = [r["pos"] is not None and r["pos"] <= 3 for r in R]
    near = [abs((r["dist"] or 0) - race["dist"]) <= 1.5 for r in R]
    p[1] = 1 if any(n and r["pos"] == 1 for n, r in zip(near, R)) else \
        -1 if sum(near) >= 3 and not any(a and b for a, b in zip(near, placed)) else 0
    p[2] = int(any(a and r["going"] == race["going"] for a, r in zip(placed, R)))
    same = [r for r in R if kind(r["course"]) == race["kind"]]
    p[3] = 1 if any(_beaten(r) <= 5 for r in same) else -1 if len(same) >= 3 else 0
    gaps = [a["day"] - b["day"] for a, b in zip(R, R[1:])]
    since = next((k for k, g in enumerate(gaps) if g >= 60), len(R) - 1) + 1  # runs since the last break, newest first
    away = race["day"] - R[0]["day"]
    b = [_beaten(r) for r in R[:since]]
    poor = not placed[0]
    if away < 60 and len(b) >= 2 and R[0]["pos"] != 1 and b[0] < 99 and all(x < y for x, y in zip(b, b[1:])):
        p[4] = 1
    elif poor and away < 60 and ((gaps and gaps[0] >= 60) or abs((R[0]["dist"] or 0) - race["dist"]) >= 3):
        p[4] = 1
    elif away >= 150:
        fresh = [placed[k] for k, g in enumerate(gaps) if g >= 60]
        p[4] = -1 if fresh and not any(fresh) else 0
    hw, hn = h.get("hot_w") or 0, h.get("hot_n") or 0
    p[5] = 1 if hw >= 1 and _beaten(R[0]) <= 10 else -1 if R[0]["pos"] == 1 and hn >= 2 and hw == 0 else 0
    p[6] = int(bool(h["rating"]) and any(r["pos"] == 1 and r["hcap"] and r["rating"] and r["rating"] >= h["rating"] for r in R))
    if R[0]["pos"] == 1:
        p[7] = -1 - int(bool(race["cls"] and R[0]["cls"] and race["cls"] < R[0]["cls"]))
    return p


def score(race: dict, horses: list) -> tuple[str | None, list]:
    pc = pace([style(h["runs"]) for h in horses])
    return pc, [points(h, race, pc) for h in horses] if pc else []


def load(hist_path: str, base) -> dict:
    from .formlines import level
    a, z = ("2026-01-01", "2027-01-01") if steam.FINAL else ("2024-01-01", "2026-01-01")
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT race_id, horse_id, date, course, going5, cls, dist, field, rating, hot_w, hot_n, p30, bsp, won"
                       " FROM features WHERE code='H' AND hcap=1 AND cls BETWEEN 6 AND 8 AND date >= ? AND date < ?", (a, z)).fetchall()
    con.close()
    db = sqlite3.connect(hist_path, timeout=60)
    gb = {r for r, in db.execute("SELECT race_id FROM races2 WHERE region='GB' AND date >= ?", (a,))}
    races: dict = {}
    for r in rows:
        if r["race_id"] in gb:
            races.setdefault(r["race_id"], []).append(r)
    past: dict = {}

    def runs(hid, day):
        if hid not in past:
            past[hid] = sorted((dict(day=date.fromisoformat(str(d)[:10]).toordinal(), course=c, dist=ds, going=going5(g),
                                     cls=level(cl, gr, str(rg or "").upper()), hcap=hc, pos=None if nf else pos,
                                     btn=ovr if ovr is not None else btn, style=st, rating=rt)
                                for d, c, ds, g, cl, gr, rg, hc, t, pos, nf, ovr, btn, st, rt in db.execute(
                                    "SELECT ra.date, ra.course, ra.dist, ra.going, ra.cls, ra.grade, ra.region, ra.hcap, ra.type, ru.pos,"
                                    " ru.nf, ru.ovr, ru.btn, ru.style, ru.rating FROM runs ru JOIN races2 ra USING(race_id)"
                                    " WHERE ru.horse_id=?", (hid,)) if code(str(t or "")) in ("H", "C")),
                               key=lambda x: x["day"], reverse=True)
        return [x for x in past[hid] if x["day"] < day]
    out: dict = {k: [] for k in ("race", "course", "year", "cls", "pace", "kind", "style", "p30", "bsp", "won", "pts")}
    seen = 0
    for i, (rid, rs) in enumerate(races.items(), 1):
        if i % 200 == 0:
            print(f"  {i}/{len(races)} races", flush=True)
        r0 = rs[0]
        day = date.fromisoformat(str(r0["date"])[:10]).toordinal()
        race = dict(kind=kind(r0["course"]), going=r0["going5"], cls=r0["cls"], dist=r0["dist"] or 0, field=r0["field"], day=day)
        horses = [dict(rating=r["rating"], hot_w=r["hot_w"], hot_n=r["hot_n"], runs=runs(r["horse_id"], day)) for r in rs]
        pc, pts = score(race, horses)
        if not pc or race["kind"] not in ("sharp", "galloping", "stiff"):
            continue
        seen += 1
        for r, h, p in zip(rs, horses, pts):
            for k, v in (("race", rid), ("course", str(r["course"])), ("year", str(r["date"])[:4]), ("cls", r["cls"]), ("pace", pc),
                         ("kind", race["kind"]), ("style", style(h["runs"]) or "?"), ("p30", r["p30"] or 0), ("bsp", r["bsp"] or 0),
                         ("won", r["won"] == 1), ("pts", p)):
                out[k].append(v)
    db.close()
    text = ("race", "course", "year", "pace", "kind", "style")
    d = {k: np.array(v, object if k in text else bool if k == "won" else float) for k, v in out.items()}
    d["pts"] = d["pts"].reshape(-1, len(STEPS))
    d["races"] = (seen, len(races))
    return d


def picks(d: dict) -> tuple[np.ndarray, np.ndarray]:
    """(clear top scorer, badly suited favourite) - one of each at most per race."""
    n, tot = len(d["bsp"]), d["pts"].sum(axis=1)
    top, bad = np.zeros(n, bool), np.zeros(n, bool)
    by: dict = {}
    for i, r in enumerate(d["race"]):
        by.setdefault(r, []).append(i)
    for ix in by.values():
        ix = np.array(ix)
        t = np.sort(tot[ix])[::-1]
        if len(ix) > 1 and t[0] > t[1]:
            k = ix[np.argmax(tot[ix])]
            top[k] = 1 < d["p30"][k] <= 21 and d["bsp"][k] > 1
        pr = d["p30"][ix]
        if (pr > 1).all():
            f = ix[np.argmin(pr)]
            bad[f] = d["pts"][f, 0] < 0 and d["bsp"][f] > 1
    return top, bad


def report(d: dict) -> str:
    n = len(d["bsp"])
    if n < 200:
        return f"Only {n} horses with enough known running styles."
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    bsp, won, tot = d["bsp"], d["won"], d["pts"].sum(axis=1)
    ok = (bsp > 1) & (d["p30"] > 1) & (d["p30"] <= 21)
    safe = np.maximum(bsp, 1.01)
    back = np.where(won, (bsp - 1) * (1 - COMM), -1.0)
    lay = np.where(won, -(bsp - 1), 1 - COMM)

    def st(m, pl=back):
        if not m.any():
            return "none"
        e = 1 / safe[m]
        return (f"{int(m.sum())} ran · {int(won[m].sum())} won v {e.sum():.1f} expected (luck covers +/-{2 * np.sqrt((e * (1 - e)).sum()):.0f}) · "
                f"profit {pl[m].mean():+.1%}")

    def two(lab, m, pl=back):
        return f"  {lab}\n     test: {st(m & ~held, pl)}\n     held-back: {st(m & held, pl)}"
    top, bad = picks(d)
    fav = np.zeros(n, bool)
    for r in set(d["race"]):
        ix = np.flatnonzero(d["race"] == r)
        if (d["p30"][ix] > 1).all():
            f = ix[np.argmin(d["p30"][ix])]
            fav[f] = bsp[f] > 1
    out = ["HARRY'S WAY OF READING A RACE, AS POINTS - GB handicap hurdles, Class 2 to 4, settled at Betfair SP after commission · points "
           "fixed before looking, nothing fitted",
           f"  {d['races'][0]} of {d['races'][1]} races had enough known running styles · " + " · ".join(
               f"{p} {len(set(d['race'][d['pace'] == p]))}" for p in GRID), "",
           two("EVERY HORSE, 20/1 or shorter", ok), "",
           two("A. CLEAR TOP SCORER in its race (judged)", top), "",
           two("B. LAY THE FAVOURITE WHEN THE RACE DOESN'T SUIT IT (judged)", bad, lay),
           two("   to compare: lay every other favourite", fav & ~bad, lay), "", "BY TOTAL POINTS (both halves together, not judged):"]
    for lab, m in (("-2 or worse", tot <= -2), ("-1 to 0", (tot >= -1) & (tot <= 0)), ("1 to 2", (tot >= 1) & (tot <= 2)),
                   ("3 to 4", (tot >= 3) & (tot <= 4)), ("5 or more", tot >= 5)):
        out.append(f"  {lab}: {st(m & ok)}")
    out.append("\nWHICH STEP CARRIES ANY WEIGHT? (not judged)")
    for k, s in enumerate(STEPS):
        v = d["pts"][:, k]
        out.append(f"  {s}\n     plus: {st((v > 0) & ok)}\n     minus: {st((v < 0) & ok)}")
    out.append("\nCLASS 3 ONLY (not judged):")
    c3 = d["cls"] == 7
    out += [f"  A: {st(top & c3)}", f"  B: {st(bad & c3, lay)}", "\nJUDGED:"]
    for lab, m, pl, sign in (("A. back the top scorer", top, back, 1), ("B. lay the badly suited favourite", bad, lay, -1)):
        a, b = m & ~held, m & held
        if min(a.sum(), b.sum()) < MIN_N:
            out.append(f"  {lab}: TOO FEW TO JUDGE ({int(a.sum())} test, {int(b.sum())} held-back; needs {MIN_N} on each)")
        else:
            e = 1 / safe[m]
            z = sign * (won[m].sum() - e.sum()) / np.sqrt((e * (1 - e)).sum())
            both = pl[a].mean() > 0 and pl[b].mean() > 0
            out.append(f"  {lab}: " + ("PASSED" if both and z >= 1.645 else "FAILED") + f" · profit on both halves: {'yes' if both else 'NO'} · "
                       f"beyond luck: {'yes' if z >= 1.645 else 'NO'}")
    return "\n".join(out)
