"""Harry 31 Dec (jockey intent, looking at Conor Ring going from Glamorgan to Musselburgh): 'change the travelling time to five hours plus for one ride.'

ANY jockey with ONE ride at the meeting, 185+ miles from home in a straight line: five hours at the pace the other tests used (110 miles = three hours).
HOME isn't on file for jockeys. It's the yard he rode most for the year before (20+ rides and a fifth of all his rides, with an address on the racecards), or if he has no such yard,
the middle of everywhere he rode that year (20+ rides). Good for a stable jockey, rough for a freelance.
Class 3, 4 and 5 jumps races in GB, jumps season. 2026 stays shut.

Two questions, each judged by itself, written down before running, 100+ on each half of the tracks:
  AT SP, 2017-24                    they win more than horses at the same price, on both halves and overall by more than the give or take
  THE NIGHT BEFORE, 2025 handicaps  the best main bookie at 6pm is worth more against SP than on others at the same price, on both halves and overall by more than the give or take
The other distances are to look at only: if the trip means something it should grow with the miles."""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import season
from .backed import halves
from .bspguess import CAP
from .cardfx import _km
from .courses import _clean
from .factors import code
from .fartrips import yards
from .jockone import END, TOP, ranks
from .lastone import MILE
from .ltoexposed import expected, short
from .market2h import give_take
from .nightintent import KNOWN, columns, like, patches, priced

HOURS5, LEAST, MAIN = 185, 100, 0.2
BANDS = (("under 3 hours (0 to 109 miles)", 0, 110), ("3 to 5 hours (110 to 184 miles)", 110, 185), ("5 HOURS PLUS (185+ miles)", 185, 9999), ("  of those, 7 hours plus (260+ miles)", 260, 9999))


def homes(at: Counter, forty: Counter, who: dict, geo: dict) -> dict:
    """{jockey: (lat, lon)} from one year's rides. at = {(course, jockey): rides}, forty = {(jockey, trainer): rides}, who = {trainer: (name, (lat, lon))}."""
    tot, best = Counter(), {}
    for (_c, j), n in at.items():
        tot[j] += n
    for (j, t), n in forty.items():
        if n >= KNOWN and n >= MAIN * tot[j] and t in who and n > best.get(j, (0,))[0]:
            best[j] = (n, who[t][1])
    return patches(at, geo) | {j: p for j, (_n, p) in best.items()}


def signs(hist) -> dict:
    """{(race, horse): (his rides at the meeting, miles from home or nan, his place the year before)} for every GB jumps ride since 2016 on a jockey we can place."""
    db = hist.db
    geo = {n: (a, b) for n, a, b in db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    who, place = yards(hist, geo), ranks(db)
    at, forty, rides, rows = defaultdict(Counter), defaultdict(Counter), Counter(), []
    for d, c, typ, reg, r, h, t, j in db.execute("SELECT ra.date, ra.course, ra.type, ra.region, ra.race_id, ru.horse_id, ru.trainer_id, ru.jockey_id FROM runs ru JOIN races2 ra USING(race_id)"
                                                 " WHERE ra.date >= '2015-01-01' AND ra.date < '2026-01-01' AND ru.jockey_id IS NOT NULL AND ru.jockey_id != ''"):
        if code(str(typ or "")) not in ("H", "C", "B"):
            continue
        d, y = str(d)[:10], str(int(d[:4]) + 1)
        at[y][(c, j)] += 1
        forty[y][(j, t)] += 1
        rides[(d, c, j)] += 1
        if reg == "GB" and d >= "2016-01-01":
            rows.append((d, c, r, h, j))
    home = {y: homes(at[y], forty[y], who, geo) for y in at}
    out = {}
    for d, c, r, h, j in rows:
        p, k = home.get(d[:4], {}).get(j), geo.get(_clean(c or ""))
        out[(r, h)] = (rides[(d, c, j)], _km(p, k) / MILE if p and k else np.nan, place.get((d[:4], j), 0))
    return out


def flags(k) -> dict:
    n, miles, place = k
    return dict(one=n == 1 and miles == miles, miles_=float(miles) if miles == miles else -1.0, place_=float(place))


def at_sp(base, s: dict) -> dict:
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = [dict(race=r, course=str(c), bsp=float(b), won=w == 1, hcap_=hc == 1) | flags(s[(r, h)]) for r, h, c, d, b, w, hc in f.execute(
        "SELECT race_id, horse_id, course, date, bsp, won, hcap FROM features WHERE code IN ('H','C') AND date >= '2017-01-01' AND date < '2025-01-01' AND bsp > 1 AND cls IN (7, 8, 9)")
        if (r, h) in s and (not season.only() or season.on(str(d)[:10]))]
    f.close()
    return {k: np.array([r[k] for r in rows], object if k in ("race", "course") else float if k in ("bsp", "miles_", "place_") else bool) for k in rows[0]} if rows else {}


def report(y: dict, x: dict) -> str:
    """y = 2017-24 at SP, x = 2025 at the night-before price."""
    out, say = [f"ONE RIDE, FIVE HOURS FROM HOME · any jockey, {HOURS5}+ miles, Class 3, 4 and 5 jumps races in GB · 2026 still shut", "", "AT SP, 2017-24"], []
    held, e = halves(y["course"]), expected(y["bsp"], y["won"], np.ones(len(y["race"]), bool))
    got = np.where(y["won"], (y["bsp"] - 1) * 0.98, -1.0)

    def sp(lab, m):
        if m.sum() < 50:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(y, e, m)
        return f"  {lab}: {int(m.sum())} rides · {int(y['won'][m].sum())} won v {e[m].sum():.0f} at their prices, {a:+.1%} (give or take {g:.0%}) · ROI {got[m].mean():+.1%}"
    far = y["one"] & (y["miles_"] >= HOURS5)
    out += [sp(lab, y["one"] & (y["miles_"] >= a) & (y["miles_"] < b)) for lab, a, b in BANDS] + ["  5 hours plus, cut up (to look at only)"]
    out += ["   " + sp(lab, far & m) for lab, m in ((f"top {TOP} jockeys", (y["place_"] >= 1) & (y["place_"] <= TOP)), ("mid-range", (y["place_"] > TOP) & (y["place_"] <= END)), ("the rest", (y["place_"] == 0) | (y["place_"] > END)),
                                                   ("handicaps", y["hcap_"]), ("not handicaps", ~y["hcap_"]), ("SP 20/1 or shorter", y["bsp"] <= 21), ("test tracks", ~held), ("held-back tracks", held))]
    k = [int((far & h).sum()) for h in (~held, held)]
    if min(k) < LEAST:
        say.append(f"  at SP: TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed on each half)")
    else:
        a, g = short(y, e, far)
        say.append(f"  at SP: {'HE MEANS IT' if a > g and all(short(y, e, far & h)[0] > 0 for h in (held, ~held)) else 'NOT SHOWN'}")
    out.append("\nTHE NIGHT BEFORE, 2025 handicaps, 20/1 or shorter, best main bookie at 6pm")
    if not x:
        return "\n".join(out + ["  no prices found", "\nVERDICT (written down before running)"] + say)
    held, v, every = halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.ones(len(x["race"]), bool)

    def night(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        d, g = like(v, m, x, every)
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · against others at the same price {d:+.1%} (give or take {g:.1%})")
    out += [night(lab, x["one"] & (x["miles_"] >= a) & (x["miles_"] < b)) for lab, a, b in BANDS]
    far = x["one"] & (x["miles_"] >= HOURS5)
    k = [int((far & h).sum()) for h in (~held, held)]
    if min(k) < LEAST:
        say.append(f"  the night before: TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed on each half)")
    else:
        (d, g), t, u = like(v, far, x, every), like(v, far, x, ~held), like(v, far, x, held)
        say.append(f"  the night before: {'REAL - next, 2026' if d > g and t[0] > 0 and u[0] > 0 else 'NOT SHOWN'}")
    return "\n".join(out + ["\nVERDICT (written down before running)"] + say)


def run(hist, hist_path: str, base) -> str:
    if not all(hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in ("geo", "cards")):
        return "The yards' addresses or the racecards aren't on file here."
    s = signs(hist)
    y = at_sp(base, s)
    if not y:
        return "No rides found."
    rows = [r | flags(s[(r["race"], r["horse"])]) for r in priced(hist_path, base, 2025) if (r["race"], r["horse"]) in s]
    x = columns(rows)
    for k in ("miles_", "place_"):
        if rows:
            x[k] = np.array([r[k] for r in rows], float)
    return report(y, x)
