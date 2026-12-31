"""Harry 31 Dec: 'okay so that night before prices and do trainer night before too.' The trainer and jockey signals all came out bang on Betfair SP (lastone, fartrips,
smalltrips, jockone). SP has seen everything by the off, so the question here is whether the bookies had seen it at 6pm THE NIGHT BEFORE.

GB Class 3, 4 and 5 jumps handicaps in 2025 (the prices start on 17 March), jumps season, the best main bookie at 6pm the night before, 20/1 or shorter, set against Betfair SP.
A race that lost a runner is paid with Rule 4 off (rulefour.py). 2026 STAYS SHUT.

  TRAINER  1 any yard, 110+ miles from home   2 its ONLY runner at the meeting, 110+ miles   3 a small yard (10-99 runners the year before), 110+ miles
  JOCKEY   4 a mid-range jockey (21st-80th the year before) with one ride at the meeting     5 the same, at a track that was 3% or less of his rides the year before
           6 ANY jockey with one ride at the meeting, 110+ miles from his patch (Harry, before any result was seen: 'maybe do all jockeys 1 ride at distance')
Where jockeys live isn't on file, so a jockey's patch is the middle of everywhere he rode the year before (20+ rides, tracks weighted by how often he was there).
Who had how many comes from who ran: horses taken out overnight aren't on file.

JUDGED, each by itself, written down before running, 100+ on each half of the tracks:
  THE SIGNAL IS REAL   those horses are worth more against SP than others at the same price, on both halves and overall by more than the give or take
  IT'S A BET           and backing them all the night before beats SP outright by more than the give or take
Six goes at it, so one 'real' by luck wouldn't be a shock: anything that passes needs 2026 before it's a mark on rule L."""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np

from .backed import halves
from .bspguess import CAP, MAXP, read
from .cardfx import _km
from .courses import _clean
from .fartrips import yards
from .jockone import END, RARE, TOP, ranks
from .lastone import FAR, MILE
from .livecheck import main_only
from .market2h import give_take
from .rulefour import Hole, named, sized, taken_off
from .smalltrips import CLASSES, FEW, MANY, sizes

YEAR, LEAST, KNOWN = 2025, 100, 20
SIGNALS = (("TRAINER: any yard, 110+ miles", "far", "home"), ("TRAINER: its only runner there, 110+ miles", "far1", "home"), ("TRAINER: a small yard, 110+ miles", "small", "home"),
           ("JOCKEY: mid-range, his only ride", "one", "rider"), ("JOCKEY: mid-range, his only ride, a track he hardly uses", "onerare", "rider"),
           ("JOCKEY: any, his only ride, 110+ miles from his patch", "onefar", "patch"))


def patches(at: Counter, geo: dict) -> dict:
    """{jockey: (lat, lon)}, the middle of the tracks he rode at the year before. at = {(course, jockey): rides}."""
    s: dict = defaultdict(lambda: [0, 0.0, 0.0])
    for (c, j), n in at.items():
        g = geo.get(_clean(c or ""))
        if g and j:
            s[j][0] += n
            s[j][1] += n * g[0]
            s[j][2] += n * g[1]
    return {j: (a / n, b / n) for j, (n, a, b) in s.items() if n >= KNOWN}


def signs(hist) -> dict:
    """{(race, horse): (address known, miles, the yard's runners there, yard's size, jockey known, jockey's place, his rides there, share of last year's rides at the track, miles from his patch)}."""
    db = hist.db
    geo = {n: (a, b) for n, a, b in db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    who, size, place = yards(hist, geo), sizes(db), ranks(db)
    at, tot = Counter(), Counter()
    for c, j, n in db.execute("SELECT ra.course, ru.jockey_id, COUNT(*) FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ra.date < ? GROUP BY 1, 2", (f"{YEAR - 1}-01-01", f"{YEAR}-01-01")):
        at[(c, j)] += n
        tot[j] += n
    rows = db.execute("SELECT ra.date, ra.course, ra.race_id, ru.horse_id, ru.trainer_id, ru.jockey_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ra.date < ?", (f"{YEAR}-01-01", f"{YEAR + 1}-01-01")).fetchall()
    sent, rides = Counter((str(d)[:10], c, t) for d, c, _r, _h, t, _j in rows), Counter((str(d)[:10], c, j) for d, c, _r, _h, _t, j in rows)
    out, home = {}, patches(at, geo)
    for d, c, r, h, t, j in rows:
        d, k = str(d)[:10], _clean(c or "")
        ok = t in who and k in geo
        out[(r, h)] = (ok, _km(who[t][1], geo[k]) / MILE if ok else np.nan, sent[(d, c, t)], size.get((str(YEAR), t), 0), bool(j), place.get((str(YEAR), j), 0), rides[(d, c, j)], at[(c, j)] / max(tot[j], 1),
                       _km(home[j], geo[k]) / MILE if j in home and k in geo else np.nan)
    return out


def priced(hist_path: str, base, year: int) -> list[dict]:
    """Every GB Class 3-5 handicapper at 20/1 or shorter with a main bookie at 6pm the night before, as paid with Rule 4 off."""
    print(f"  the bookies' prices, GB {year}", flush=True)
    got = read(hist_path, base, year, region="GB")
    races, _why = sized(got, named(hist_path, got))
    if sum(not r[4] for r in races) < 30:
        return []
    hole, out = Hole(races), []
    for rid, rs, b0, b1, lost, _seen in races:
        if rs[0]["cls"] not in CLASSES:
            continue
        away = taken_off(hole.size(len(rs), b0, b1)) if lost else 0.0
        for r in rs:
            p = max(main_only(r["now"]).values(), default=0.0)
            if 1 < p <= MAXP and r["bsp"] and r["bsp"] > 1:
                out.append(dict(race=rid, horse=r["horse"], course=r["course"], day=r["day"], took=p, paid=1 + (p - 1) * (1 - away), bsp=r["bsp"], won=r["won"] == 1, cut=away, lost=lost))
    return out


def columns(rows: list[dict]) -> dict:
    return {k: np.array([r[k] for r in rows], object if k in ("race", "horse", "course", "day") else float if k in ("took", "paid", "bsp", "cut") else bool) for k in rows[0]} if rows else {}


def load(hist, hist_path: str, base) -> dict:
    s, rows = signs(hist), []
    for r in priced(hist_path, base, YEAR):
        k = s.get((r["race"], r["horse"]))
        if not k:
            continue
        known, miles, sent, size, rider, place, rides, share, trip = k
        far, one = known and miles >= FAR, TOP < place <= END and rides == 1
        rows.append(r | dict(home=known, rider=rider, far=far, far1=far and sent == 1, small=far and FEW <= size < MANY, one=one, onerare=one and share <= RARE, patch=trip == trip, onefar=rides == 1 and trip >= FAR))
    return columns(rows)


def like(v, flag, x, m) -> tuple[float, float]:
    """(how much more the flagged horses are worth than others at the same price, give or take)."""
    v, flag, lt, race = v[m], flag[m].astype(float), np.log(x["took"][m]), x["race"][m].astype(str)
    X = np.column_stack([np.ones(len(v)), flag, lt, lt ** 2, x["lost"][m].astype(float), x["cut"][m]])
    inv = np.linalg.pinv(X.T @ X)
    b = inv @ X.T @ v
    e, i = X * (v - X @ b)[:, None], np.unique(race, return_inverse=True)[1]
    s = np.column_stack([np.bincount(i, c) for c in e.T])
    return float(b[1]), 2 * float(np.sqrt((inv @ (s.T @ s) @ inv)[1, 1]))


def report(x: dict) -> str:
    held, v = halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1
    got = np.where(x["won"], x["paid"] - 1, -1.0)

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} horses · night-before price worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}")
    every = np.ones(len(v), bool)
    out = [f"INTENT AT THE NIGHT-BEFORE PRICE · GB Class 3, 4 and 5 jumps handicaps, {YEAR}, best main bookie at 6pm, 20/1 or shorter, as paid with Rule 4 off · 2026 still shut", "", row("EVERY HORSE", every)]
    say = []
    for lab, c, known in SIGNALS:
        A, m = x[c], x[known]
        out += [f"\n{lab}", row("with it", A)]
        if min(int((A & h).sum()) for h in (held, ~held)) < LEAST:
            say.append(f"  {lab}: TOO FEW TO JUDGE ({int((A & ~held).sum())} and {int((A & held).sum())}, {LEAST} needed on each half)")
            continue
        (d, g), t, u = like(v, A, x, m), like(v, A, x, m & ~held), like(v, A, x, m & held)
        out.append(f"  against others at the same price: {d:+.1%} (give or take {g:.1%}) · test tracks {t[0]:+.1%} · held-back tracks {u[0]:+.1%}")
        real = d > g and t[0] > 0 and u[0] > 0
        say.append(f"  {lab}: {'REAL' if real else 'NOT SHOWN'}" + (", AND A BET" if real and v[A].mean() > give_take(v[A], x["race"][A]) else ", but not a bet by itself" if real else ""))
    out += ["\nTO LOOK AT ONLY", row("a yard's only runner 110+ miles away AND a mid-range jockey's only ride", x["far1"] & x["one"]), row("yards under 110 miles from home", x["home"] & ~x["far"])]
    return "\n".join(out + ["\nVERDICT (written down before running)"] + say)


def run(hist, hist_path: str, base) -> str:
    if not all(hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in ("geo", "cards")):
        return "The yards' addresses or the racecards aren't on file here."
    x = load(hist, hist_path, base)
    return report(x) if x else "No night-before prices found."
