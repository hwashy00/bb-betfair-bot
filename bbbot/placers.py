"""Harry 27 Dec: 'can we see which of the horses had a higher place rate? you can kinda tell a horse will rather win or be nowhere - that's like the old hot form: if
back to best they'll win, but if not they won't be anywhere near it'.

Jumps handicaps in GB and Ireland, jumps season, 2016-25 (2026 locked). A horse is compared with every other horse at the SAME Betfair SP in the SAME size of field:
does it win its share, and does it get PLACED its share? Placed = in the places bookies usually pay in a handicap (5-7 runners two, 8-15 three, 16+ four).
Three sorts of horse, told from its record before the day of the race:
  GOOD OLD FORM   forgotten.py's rule exactly (ran close to one that has won since, beaten since, mark no higher, fit)
  WIN OR NOWHERE  in its last 8 jumps runs (5 at least): it has won, and it has more wins than 2nds and 3rds put together
  STEADY          in its last 8 jumps runs (5 at least): three or more 2nds and 3rds, and more than twice as many of them as wins

JUDGED, written down before running, on both halves of the tracks and overall by more than the give or take, 500+ horses on each half:
  1. good old form gets placed LESS than others at its price
  2. win or nowhere gets placed LESS
  3. steady gets placed MORE
Each stands on its own. A pass says which horses suit an each-way bet; whether each way then pays on rule L's bets is the next test. 2026 opens once (BB_FINAL=1)."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import ownsp, season, steam
from .backed import halves
from .forgotten import CLEAR, FIT, ability, careers
from .market2h import give_take

LAST, LEAST, ENOUGH, TOP = 8, 5, 500, 34.0
SORTS = (("GOOD OLD FORM", -1), ("WIN OR NOWHERE", -1), ("STEADY", 1))      # -1: he says placed less; +1: placed more


def terms(field: int) -> tuple[int, float]:
    """(places paid, share of the odds) in a handicap."""
    return (0, 0.0) if field < 5 else (2, 0.25) if field < 8 else (3, 0.2) if field < 12 else (3, 0.25) if field < 16 else (4, 0.25)


def record(past: list[tuple]) -> tuple[bool, bool]:
    """(win or nowhere, steady). past: [(day, race, won, finished, ..., place)] oldest first, before the day of the race."""
    last = past[-LAST:]
    if len(last) < LEAST:
        return False, False
    won, near = sum(p == 1 for p in last), sum(p in (2, 3) for p in last)
    return won >= 1 and won > near, near >= 3 and near > 2 * won


def expected(bsp: np.ndarray, field: np.ndarray, y: np.ndarray, bands: int = 25) -> np.ndarray:
    """How often horses at this SP in this size of field do it."""
    lb = np.log(bsp)
    b = np.searchsorted(np.quantile(lb, np.linspace(0, 1, bands + 1)[1:-1]), lb)
    cell = np.clip(field, 5, 18).astype(int) * 100 + b
    _u, ix = np.unique(cell, return_inverse=True)
    return (np.bincount(ix, y) / np.bincount(ix))[ix]


def load(hist_path: str, base, first: str, last: str) -> dict:
    db = sqlite3.connect(hist_path, timeout=120)
    print("  every jumps run and what each horse did next", flush=True)
    runs, field = careers(db, f"{int(first[:4]) - 2}-01-01", last)
    place, seq = {}, {}
    from .factors import code
    for d, typ, rid, h, pos, nf in db.execute("SELECT ra.date, ra.type, ra.race_id, ru.horse_id, ru.pos, ru.nf FROM runs ru JOIN races2 ra USING(race_id)"
                                              " WHERE ra.date >= ? AND ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id", (f"{int(first[:4]) - 2}-01-01", last)):
        if code(str(typ or "")) in ("H", "C"):
            p = 99 if nf or pos is None else int(pos)
            place[(rid, h)] = p
            seq.setdefault(h, []).append((str(d)[:10], p))
    db.close()
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    got = f.execute("SELECT race_id, horse_id, date, course, field, bsp, rating, days_off FROM features WHERE hcap=1 AND code IN ('H','C') AND date >= ? AND date < ?", (first, last)).fetchall()
    f.close()
    out: dict = {k: [] for k in ("race", "course", "day", "field", "bsp", "won", "placed", "share", "sort")}
    print(f"  {len(got)} runners", flush=True)
    for rid, h, d, crs, n, bsp, mark, off in got:
        day, (pays, frac) = str(d)[:10], terms(int(n or 0))
        if not pays or not bsp or not 1 < bsp <= TOP or (rid, h) not in place or (season.only() and not season.on(day)):
            continue
        a, unwon, low = ability(h, day, mark, runs, field)
        old = a == a and a >= CLEAR and unwon and low and off is not None and off <= FIT
        boom, steady = record([p for x, p in seq.get(h, ()) if x < day])
        p = place[(rid, h)]
        for k, v in zip(out, (rid, str(crs), day, n, bsp, p == 1, p <= pays, frac, (old, boom, steady))):
            out[k].append(v)
    return {k: np.array(v, object if k in ("race", "course", "day") else bool if k in ("won", "placed", "sort") else float) for k, v in out.items()}


def report(x: dict, what: str) -> str:
    held, race = halves(x["course"]), x["race"]
    ew, ep = expected(x["bsp"], x["field"], x["won"].astype(float)), expected(x["bsp"], x["field"], x["placed"].astype(float))
    back = np.where(x["placed"], (x["bsp"] - 1) * x["share"] + 1, 0.0) - 1      # the place half of a £1 each-way bet at SP
    eb = expected(x["bsp"], x["field"], back)

    def rate(m, y, e):
        """(share more or less than horses at the same price, give or take)"""
        return float((y[m] - e[m]).mean() / e[m].mean()), float(give_take(y[m] - e[m], race[m]) / e[m].mean())
    out = [f"JUMPS HANDICAPS, {what}: {len(race)} runners, 33/1 or shorter. Everything is against other horses at the same SP in the same size of field"]
    verdict = []
    yr = np.array([d[:4] for d in x["day"]])
    for k, (name, way) in enumerate(SORTS):
        s = x["sort"][:, k]
        out.append(f"\n{name} ({int(s.sum())} runners)")
        if min((s & held).sum(), (s & ~held).sum()) < ENOUGH:
            verdict.append((name, "TOO FEW"))
            out.append("  too few")
            continue
        w, p = rate(s, x["won"].astype(float), ew), rate(s, x["placed"].astype(float), ep)
        t, h = (rate(s & q, x["placed"].astype(float), ep)[0] for q in (~held, held))
        out += [f"  won {x['won'][s].mean():.1%}, others {ew[s].mean():.1%}: {w[0]:+.1%} (give or take {w[1]:.1%})",
                f"  PLACED {x['placed'][s].mean():.1%}, others {ep[s].mean():.1%}: {p[0]:+.1%} (give or take {p[1]:.1%}) · test {t:+.1%} · held-back {h:+.1%}",
                f"  when it doesn't win, placed {x['placed'][s & ~x['won']].mean():.1%}, others {(ep[s] - ew[s]).mean() / (1 - ew[s]).mean():.1%}",
                f"  the place half of an each-way bet at SP: {back[s].mean():+.1%} a bet, others {eb[s].mean():+.1%}"]
        eras = [(f"{a}-{b[2:]}", s & (yr >= a) & (yr <= b)) for a, b in (("2016", "2020"), ("2021", "2025"))]
        bits = [f"{lab} {rate(m, x['placed'].astype(float), ep)[0]:+.1%}" for lab, m in eras if m.sum() >= 200]
        if len(bits) > 1:
            out.append("  placed, by years: " + " · ".join(bits))
        ok = way * t > 0 and way * h > 0 and way * p[0] > p[1]
        verdict.append((name, f"{'YES' if ok else 'NO'} - placed {'less' if way < 0 else 'more'} than its price says" if ok else f"NO - doesn't get placed {'less' if way < 0 else 'more'} than its price says"))
    return "\n".join(out) + "\n\nJUDGED:\n" + "\n".join(f"  {n}: {v}" for n, v in verdict)


def run(hist_path: str, base) -> str:
    first, last = ("2026-01-01", "2027-01-01") if steam.FINAL else ("2016-01-01", "2026-01-01")
    x = load(hist_path, base, first, last)
    if len(x["race"]) < 2 * ENOUGH:
        return "Not enough runners to go on"
    return (ownsp.opened(hist_path, "--placers") + "\n" if steam.FINAL else "") + report(x, "2026" if steam.FINAL else "2016-25")
