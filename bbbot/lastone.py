"""Harry 30 Dec (trainer intent): 'a trainer sends 2/3 somewhere, anything over 3 hours - could we test backing the last horse if the other 2 come nowhere near it.'

A yard sends exactly 2 or 3 horses to a meeting, each in a different race, and it is a long way from home. The earlier ones flop. Back the last.
  FAR      110+ miles in a straight line: about three hours in a horsebox. Where a yard is comes from the racecards (2023 on), used for all years: yards seldom move.
           A yard that packed up before 2023 has no address on file and is left out.
  NOWHERE  every earlier one finished outside the first three and was beaten 10+ lengths, or didn't finish
It can only be bet on the day, once the others have run, so it's set against Betfair SP and the 30-minute price, never the night before.

Jumps meetings, GB and Ireland, jumps season, 2016-24, SP 20/1 or shorter. Each % is how many more or fewer winners than all horses at the same price. 2025 and 2026 stay shut.

JUDGED, written down before running, 100+ on each half of the tracks: IT WORKS if the last one wins more than its price says on both halves, and overall by more than the
give or take. Everything else is to look at only."""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import season
from .backed import halves
from .bspguess import MAXP
from .cardfx import _km, _town, _txt
from .cards import cards
from .courses import _clean
from .factors import _bfnorm
from .ltoexposed import expected, short
from .yardday import _hhmm

FIRST, LAST = "2016-01-01", "2025-01-01"
MILE, FAR, NEAR, LENGTHS, ENOUGH = 1.609, 110, 50, 10.0, 100


def addresses(hist) -> dict:
    """{trainer_id: (lat, lon)}, from the town most of its racecards give."""
    geo = {n: (a, b) for n, a, b in hist.db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    seen: dict = defaultdict(Counter)
    for _rid, _d, rc in cards(hist):
        for rn in rc.get("runners") or []:
            t = _town(_txt(rn.get("trainer_location")))
            if t in geo:
                seen[rn.get("trainer_id")][t] += 1
    return {k: geo[c.most_common(1)[0][0]] for k, c in seen.items() if k}


def flop(pos, nf, ovr) -> bool:
    return bool(nf) or bool(pos and pos > 3 and ovr is not None and ovr >= LENGTHS)


def days_out(runs: list) -> list:
    """runs = one yard's runners at one meeting, (off, race, horse, pos, nf, ovr). For each after the first: (race, horse, how many sent, is it the last, did every earlier
    one flop). Nothing unless it sent 2 or 3, all in different races."""
    runs = sorted(runs)
    if len(runs) not in (2, 3) or len({r[1] for r in runs}) != len(runs) or len({r[0] for r in runs}) != len(runs):
        return []
    return [(r[1], r[2], len(runs), i == len(runs) - 1, all(flop(*q[3:]) for q in runs[:i])) for i, r in enumerate(runs) if i]


def load(hist, base) -> tuple[dict, str]:
    where = addresses(hist)
    print(f"  {len(where)} yards with an address", flush=True)
    geo = {n: (a, b) for n, a, b in hist.db.execute("SELECT name, lat, lon FROM geo WHERE lat IS NOT NULL")}
    meet, dist, unknown, n = defaultdict(list), {}, 0, 0
    for day, course, off, rid, horse, pos, nf, ovr, tid in hist.db.execute(
            "SELECT ra.date, ra.course, ra.off, ra.race_id, ru.horse_id, ru.pos, ru.nf, ru.ovr, ru.trainer_id FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= ? AND ra.date < ? AND ra.region IN ('GB', 'IRE')", (FIRST, LAST)):
        day, c = str(day)[:10], _clean(course or "")
        if not tid or (season.only() and not season.on(day)):
            continue
        n += 1
        if tid not in where or c not in geo:
            unknown += 1
            continue
        if (tid, c) not in dist:
            dist[(tid, c)] = _km(where[tid], geo[c]) / MILE
        meet[(day, c, tid)].append((_hhmm(off), rid, horse, pos, nf, ovr))
    out = {}
    for (_day, c, tid), rs in meet.items():
        for rid, horse, sent, last, flopped in days_out(rs):
            out[(rid, horse)] = (dist[(tid, c)], sent, last, flopped)
    p30 = {(str(d)[:10], _bfnorm(v or ""), _bfnorm(h or "")): p for d, v, h, p in hist.db.execute("SELECT day, venue, name, p30 FROM bfhist WHERE p30 > 1 AND day >= ? AND day < ?", (FIRST, LAST))}
    name = dict(((r, h), x) for r, h, x in hist.db.execute("SELECT ru.race_id, ru.horse_id, ru.horse FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ra.date < ?", (FIRST, LAST)) if (r, h) in out)
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    got = f.execute("SELECT race_id, horse_id, course, date, hcap, bsp, won FROM features WHERE code IN ('H','C','B') AND date >= ? AND date < ? AND bsp > 1 AND bsp <= ?", (FIRST, LAST, MAXP)).fetchall()
    f.close()
    rows = []
    for r, h, c, d, hc, b, w in got:
        d = str(d)[:10]
        if season.only() and not season.on(d):
            continue
        k = out.get((r, h), (np.nan, 0, False, False))
        rows.append((r, str(c), d, hc == 1, b, w == 1, *k, p30.get((d, _bfnorm(_clean(c)), _bfnorm(name.get((r, h)) or "")), np.nan) if k[1] else np.nan))
    names = ("race", "course", "day", "hcap", "bsp", "won", "miles", "sent", "last", "flopped", "p30")
    kinds = dict(hcap=bool, won=bool, bsp=float, miles=float, sent=float, last=bool, flopped=bool, p30=float)
    return ({k: np.array(v, kinds.get(k, object)) for k, v in zip(names, zip(*rows))} if rows else {}), f"  the yard's address is on file for {1 - unknown / max(n, 1):.0%} of {n} runners"


def report(x: dict, note: str = "") -> str:
    held, n = halves(x["course"]), len(x["race"])
    e = expected(x["bsp"], x["won"], np.ones(n, bool))
    far, near, sent = x["miles"] >= FAR, x["miles"] < NEAR, x["sent"] > 0
    A = sent & far & x["last"] & x["flopped"]

    def row(lab, m):
        if m.sum() < 50:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        q = m & (x["p30"] > 1)
        move = np.minimum(x["p30"][q] / x["bsp"][q], 3) - 1
        return (f"  {lab} (n{int(m.sum())}): {a:+.1%} (give or take {g:.1%}) · {int(x['won'][m].sum())} won v {e[m].sum():.0f} · every one backed at SP {np.where(x['won'][m], (x['bsp'][m] - 1) * 0.98, -1.0).mean():+.1%}"
                + (f" · 30-min price against SP {move.mean():+.1%}, shorter {np.mean(move > 0):.0%}" if q.sum() >= 50 else ""))
    out = [f"THE LAST ONE HOME · yards sending 2 or 3 a long way, jumps meetings, GB and Ireland, jumps season 2016-24, SP 20/1 or shorter · {n} runners", note,
           "  each % is more or fewer winners than all horses at the same price", f"\nJUDGED · {FAR}+ miles from home, the earlier ones came nowhere, back the last", row("THE LAST ONE", A),
           "   " + row("test tracks", A & ~held), "   " + row("held-back tracks", A & held),
           "\nIS IT THE TRAVELLING OR THE FLOPS? (to look at only)", row("far, last one, an earlier one ran well", sent & far & x["last"] & ~x["flopped"]),
           row(f"under {NEAR} miles, last one, earlier ones flopped", sent & near & x["last"] & x["flopped"]), row(f"{NEAR} to {FAR} miles, last one, earlier ones flopped", sent & ~far & ~near & x["last"] & x["flopped"]),
           row("far, the middle one of three after the first flopped", sent & far & ~x["last"] & x["flopped"]),
           "\nTHE LAST ONE, CUT UP (to look at only)", row("sent 2", A & (x["sent"] == 2)), row("sent 3", A & (x["sent"] == 3)), row("110 to 175 miles", A & (x["miles"] < 175)), row("175 miles or more", A & (x["miles"] >= 175)),
           row("handicaps", A & x["hcap"]), row("not handicaps", A & ~x["hcap"]), row("SP under 5/1", A & (x["bsp"] < 6)), row("SP 5/1 to 20/1", A & (x["bsp"] >= 6))]
    years = np.array([d[:4] for d in x["day"]])
    out.append("  by year: " + " · ".join(f"{y} {short(x, e, A & (years == y))[0]:+.0%} (n{int((A & (years == y)).sum())})" for y in sorted(set(years)) if (A & (years == y)).sum() >= 20))
    k = [int((A & h).sum()) for h in (~held, held)]
    if min(k) < ENOUGH:
        return "\n".join(out + [f"\nVERDICT: TOO FEW TO JUDGE ({k[0]} and {k[1]}, {ENOUGH} needed on each half)"])
    a, g = short(x, e, A)
    ok = all(short(x, e, A & h)[0] > 0 for h in (held, ~held)) and a > g
    return "\n".join(out + [f"\nVERDICT (written down before running): {'IT WORKS - next, 2025' if ok else 'NOT SHOWN'}"])


def run(hist, base) -> str:
    if not all(hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in ("geo", "cards", "bfhist")):
        return "The yards' addresses, the racecards or Betfair's history aren't on file here."
    x, note = load(hist, base)
    return report(x, note) if x else "No runners found."
