"""Harry 31 Dec (jockey intent): 'what about jockey changes, but jockey upgrades. However not the big jockeys, like a jockey that can do a job so it's not obvious. Compare
jockeys that don't ride very often for the trainer in the last year.'

A QUIET UPGRADE, everything counted over the 12 months before the race:
  a different jockey from the horse's last jumps run, and a better one: his win rate is 3 points or more higher (30+ rides each)
  he can do a job but isn't a big name: 21st to 80th for jumps winners the calendar year before, GB-based
  he hardly rides for the yard: 3 rides or fewer for it, out of 20+ runners it has had
The rides are who actually rode; a change made overnight can't be told from one on the card.

GB Class 3, 4 and 5 jumps handicaps in 2025, the best main bookie at 6pm the night before, 20/1 or shorter, as paid with Rule 4 off, against Betfair SP. 2026 stays shut.
JUDGED, written down before running, 100+ on each half of the tracks:
  REAL   worth more against SP than others at the same price, on both halves and overall by more than the give or take
  A BET  and backing them all the night before beats SP outright by more than the give or take
The same horses at SP in 2017-24, and every other kind of jockey change, are to look at only."""
from __future__ import annotations

import sqlite3
from collections import Counter, deque
from datetime import date
from itertools import groupby

import numpy as np

from . import season
from .backed import halves
from .bspguess import CAP
from .factors import code
from .jockone import END, TOP, ranks
from .ltoexposed import expected, short
from .market2h import give_take
from .nightintent import columns, like, priced

YEAR, LEAST = 2025, 100
POINTS, RIDES, SELDOM, YARD = 0.03, 30, 3, 20


def signs(hist, year: int = YEAR, named: dict | None = None) -> dict:
    """{(race, horse): (changed, today's win rate less last time's or nan, today's jockey's place last year, his rides for the yard, the yard's runners)}, 12 months before the race.
    `named` = {(race, horse): jockey on the card}: today's jockey is the one it names, and a horse it doesn't name one for is left out. What went before is always who rode."""
    place, last, out = ranks(hist.db, f"{year}-01-01"), {}, {}
    seen, rode, won, pair, yard = deque(), Counter(), Counter(), Counter(), Counter()
    q = hist.db.execute("SELECT ra.date, ra.type, ra.region, ra.race_id, ru.horse_id, ru.pos, ru.nf, ru.trainer_id, ru.jockey_id FROM runs ru JOIN races2 ra USING(race_id)"
                        " WHERE ra.date >= '2015-01-01' AND ra.date < ? ORDER BY substr(ra.date, 1, 10)", (f"{year + 1}-01-01",))
    for d, rows in groupby(q, key=lambda r: str(r[0])[:10]):
        now, rows = date.fromisoformat(d).toordinal(), [r for r in rows if code(str(r[1] or "")) in ("H", "C", "B") and r[8]]
        while seen and seen[0][0] < now - 365:
            _n, j, t, w = seen.popleft()
            rode[j] -= 1
            won[j] -= w
            pair[(t, j)] -= 1
            yard[t] -= 1
        for _d, _typ, reg, rid, h, _pos, _nf, t, j in rows:
            was, j = last.get(h), j if named is None else named.get((rid, h))
            if reg == "GB" and was and j and d >= "2016-01-01":
                up = won[j] / rode[j] - won[was] / rode[was] if min(rode[j], rode[was]) >= RIDES else np.nan
                out[(rid, h)] = (j != was, up, place.get((d[:4], j), 0), pair[(t, j)], yard[t])
        for _d, _typ, _reg, _rid, h, pos, nf, t, j in rows:                 # nothing from today until the day is done
            w = int(pos == 1 and not nf)
            seen.append((now, j, t, w))
            rode[j] += 1
            won[j] += w
            pair[(t, j)] += 1
            yard[t] += 1
            last[h] = j
    return out


KINDS = ("quiet", "regular", "bigname", "rarenot", "down", "same")


def flags(k) -> dict:
    """The kinds of jockey booking. quiet = the one that's judged."""
    changed, up, place, forty, had = k
    better, mid, seldom = changed and up >= POINTS, TOP < place <= END, forty <= SELDOM and had >= YARD
    return dict(quiet=better and mid and seldom, regular=better and mid and forty > SELDOM, bigname=better and 1 <= place <= TOP, rarenot=changed and mid and seldom and up < POINTS,
                down=changed and up <= -POINTS, same=not changed)


LABELS = dict(quiet="A QUIET UPGRADE", regular="the same, but he rides for the yard a lot", bigname=f"an upgrade to a top {TOP} jockey (the obvious one)",
              rarenot="a mid-range jockey who hardly rides for the yard, no upgrade", down="a downgrade", same="same jockey as last time")


def history(base, s: dict) -> dict:
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = []
    for r, h, c, d, b, w in f.execute("SELECT race_id, horse_id, course, date, bsp, won FROM features WHERE hcap = 1 AND code IN ('H','C') AND date >= '2017-01-01' AND date < '2025-01-01' AND bsp > 1 AND bsp <= 21"
                                      " AND cls IN (7, 8, 9)"):
        k = s.get((r, h))
        if k and (not season.only() or season.on(str(d)[:10])):
            rows.append(dict(race=r, course=str(c), bsp=float(b), won=w == 1) | flags(k))
    f.close()
    return columns([dict(x, horse="", day="", took=0.0, paid=0.0, cut=0.0, lost=False) for x in rows])


def report(x: dict, y: dict) -> str:
    """x = 2025 at the night-before price, y = 2017-24 at SP."""
    held, v = halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1
    got, every = np.where(x["won"], x["paid"] - 1, -1.0), np.ones(len(v), bool)

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        d, g = like(v, m, x, every) if 0 < m.sum() < len(v) else (None, None)
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}" + ("" if d is None else f" · against others at the same price {d:+.1%} (give or take {g:.1%})"))
    A = x["quiet"]
    out = [f"A QUIET JOCKEY UPGRADE · GB Class 3, 4 and 5 jumps handicaps, {YEAR}, best main bookie at 6pm the night before, 20/1 or shorter, as paid with Rule 4 off · 2026 still shut",
           f"  a better jockey than last time ({POINTS * 100:.0f}+ points on win rate), not a top {TOP} name, {SELDOM} rides or fewer for the yard in the last year", "", row("EVERY HORSE", every), "\nJUDGED", row(LABELS["quiet"], A)]
    if min(int((A & h).sum()) for h in (held, ~held)) < LEAST:
        say = f"TOO FEW TO JUDGE ({int((A & ~held).sum())} and {int((A & held).sum())}, {LEAST} needed on each half)"
    else:
        (d, g), t, u = like(v, A, x, every), like(v, A, x, ~held), like(v, A, x, held)
        out.append(f"     test tracks {t[0]:+.1%} · held-back tracks {u[0]:+.1%}, against others at the same price")
        real = d > g and t[0] > 0 and u[0] > 0
        say = "NOT SHOWN" if not real else "REAL, AND A BET - next, 2026" if v[A].mean() > give_take(v[A], x["race"][A]) else "REAL, but not a bet by itself - next, 2026"
    out += ["\nOTHER KINDS OF BOOKING (to look at only)"] + [row(LABELS[k], x[k]) for k in KINDS[1:]]
    if y:
        e = expected(y["bsp"], y["won"], np.ones(len(y["race"]), bool))
        out.append("\nTHE SAME AT SP, 2017-24, SP 20/1 or shorter (to look at only)")
        for k in KINDS:
            m = y[k]
            if m.sum() < 50:
                out.append(f"  {LABELS[k]}: too few (n{int(m.sum())})")
                continue
            a, g = short(y, e, m)
            out.append(f"  {LABELS[k]}: {int(m.sum())} horses · {int(y['won'][m].sum())} won v {e[m].sum():.0f} at their prices, {a:+.1%} (give or take {g:.0%}) · ROI {np.where(y['won'][m], (y['bsp'][m] - 1) * 0.98, -1.0).mean():+.1%}")
    return "\n".join(out + [f"\nVERDICT (written down before running): {say}"])


def run(hist, hist_path: str, base) -> str:
    s = signs(hist)
    rows = [r | flags(s[(r["race"], r["horse"])]) for r in priced(hist_path, base, YEAR) if (r["race"], r["horse"]) in s]
    return report(columns(rows), history(base, s)) if rows else "No night-before prices found."
