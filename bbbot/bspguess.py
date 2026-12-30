"""Harry 23 Dec: 'build a model that matches near BSP, then load prices night before, anything way above our BSP prediction
we back'.

Step 1: from what was known at 6pm the night before, guess Betfair SP. Step 2: back a horse when a bookie's 6pm price is 10%+
bigger than the guess (20/1 or shorter). GB handicap hurdles and chases, 17 March - December 2025; 2026 locked.

The guess = the average bookie price with the margin taken out, nudged by what it learns from past races: how prices have moved
since they opened, how far the bookies disagree, race and form facts. Each half of the tracks is guessed ONLY from what was
learnt on the other half. What is learnt is fair price / SP, so 'our SP' is the price at which a bet is worth exactly nothing.

JUDGED, written down before running, on the best bookie price: 100+ bets on each half, and worth over 0 against SP by more
than the give or take on both. No commission: these are bookie bets. Races that lost a runner after 6pm are binned as well as
the data allows (bookies would cut your price)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from collections import Counter
from datetime import datetime, timedelta

import numpy as np

from . import season, steam
from .market2h import give_take
from .oddshist import _dec, is_exchange
from .shorten import CAP, ridge
from .tenam import START, UK

EDGE, MAXP, MIN_BK, MIN_N = 1.10, 21.0, 3, 100
MIN_BOOK, GREW = 1.05, 0.05   # average bookie's book over those who ran: below this at 6pm, or this much bigger by the off = a horse came out
NO_HUNTERS = " AND COALESCE(rtype,'') != 'hunters'''"   # form in points isn't in the database
FACTS = ("hurdle", "class", "field size", "won last time", "didn't finish last time", "4th or worse last two", "days off", "first handicap",
         "4 or fewer jumps runs", "20+ jumps runs", "won at the trip", "placed on the ground", "ran well at a similar track", "up in class",
         "down in class", "mark up over 2 runs", "last race worked out")
PRICES = ("fair price", "fair price squared", "bookies' margin", "how far the bookies disagree", "best price v the average",
          "move since the first prices", "how many bookies")


def night(off: datetime) -> datetime:
    d = off.astimezone(UK).date() - timedelta(days=1)
    return datetime(d.year, d.month, d.day, 18, tzinfo=UK)


def book(odds: list, when: datetime) -> tuple[dict, dict]:
    """({bookie: price on offer at `when`}, {bookie: its first price}) - no exchanges, nothing after `when`."""
    now, first = {}, {}
    for o in odds or []:
        b = str(o.get("bookmaker") or "").strip()
        if not b or is_exchange(b):
            continue
        hs = []
        for h in o.get("history") or []:
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if t <= when:
                hs.append((t, _dec(h.get("decimal"))))
        if hs:
            hs.sort(key=lambda x: x[0])
            if hs[-1][1]:  # its latest entry is a real price, not 'suspended'
                now[b] = hs[-1][1]
                first[b] = next(p for _t, p in hs if p)
    return now, first


def facts(r) -> list:
    z = lambda x, d=0.0: d if x is None else float(x)  # noqa: E731
    p1, p2 = r["pos1"], r["pos2"]
    return [r["code"] == "H", z(r["cls"], 8), np.log(max(z(r["field"], 8), 1)), p1 == 1, p1 == 99,
            p1 is not None and p2 is not None and p1 >= 4 and p2 >= 4, np.log1p(min(z(r["days_off"], 60), 700)), z(r["n_hcap"]) == 0,
            z(r["n_jumps"]) <= 4, z(r["n_jumps"]) >= 20, z(r["trip_w"]) >= 1, z(r["go_pl"]) >= 1, z(r["shp_rw"]) >= 1, z(r["cls_chg"]) < 0,
            z(r["cls_chg"]) > 0, float(np.clip(z(r["rating_chg2"]), -10, 10)), z(r["hot_w"]) >= 1]


def build(races: dict) -> tuple[dict, dict]:
    """{race: [dict(course, field, bsp, won, now, first, late, facts)]} -> arrays + races left out."""
    why: Counter = Counter()
    out: dict = {k: [] for k in ("race", "horse", "course", "bsp", "won", "best", "avg", "fair", "X", "F", "now")}
    for rid, rs in races.items():
        if len(rs) < 2 or len(rs) != rs[0]["field"] or any(len(r["now"]) < MIN_BK or not r["late"] for r in rs):
            why["not every horse priced by 3+ bookies"] += 1
            continue
        inv = [float(np.mean([1 / p for p in r["now"].values()])) for r in rs]
        b0, b1 = sum(inv), sum(1 / r["late"] for r in rs)
        if b0 < MIN_BOOK or b1 - b0 > GREW:
            why["a horse came out"] += 1
            continue
        for r, v in zip(rs, inv):
            if not r["bsp"] or r["bsp"] <= 1:
                continue
            ps, fair = np.array(list(r["now"].values())), b0 / v
            lf = np.log(fair)
            mv = np.mean([np.log(r["first"][b] / p) for b, p in r["now"].items()])
            out["X"].append([lf, lf * lf, b0, float(np.std(np.log(ps))), float(np.log(ps.max() * v)), float(np.clip(mv, -0.6, 0.6)), len(ps)])
            for k, x in (("race", rid), ("horse", r.get("horse")), ("course", r["course"]), ("bsp", r["bsp"]), ("won", r["won"] == 1), ("best", ps.max()), ("avg", 1 / v),
                         ("fair", fair), ("F", r["facts"]), ("now", r["now"])):
                out[k].append(x)
    d = {k: np.array(v, object if k in ("race", "horse", "course") else bool if k == "won" else float) for k, v in out.items() if k != "now"}
    d["X"], d["F"] = d["X"].reshape(-1, len(PRICES)), d["F"].reshape(-1, len(FACTS))
    d["now"] = out["now"]
    return d, dict(why)


def load(hist_path: str, base, year: int = 0, hcap: int = 1, region: str = "GB", summer: bool = False) -> tuple[dict, dict]:
    """The year's night-before prices, jumps season only (season.py) unless summer=True."""
    return build(read(hist_path, base, year, hcap, region, summer))


def read(hist_path: str, base, year: int = 0, hcap: int = 1, region: str = "GB", summer: bool = False) -> dict:
    """{race: its runners with every bookie's price at 6pm the night before}, nothing left out yet."""
    year = year or (steam.LOCK_YEAR if steam.FINAL else 2025)
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT race_id, horse_id, off, course, code, cls, field, bsp, won, pos1, pos2, days_off, n_hcap, n_jumps, trip_w,"
                       " go_pl, shp_rw, cls_chg, rating_chg2, hot_w FROM features WHERE hcap=? AND code IN ('H','C') AND date >= ? AND date < ?",
                       (int(hcap), max(START, f"{year}-01-01"), f"{year + 1}-01-01")).fetchall()
    con.close()
    if season.only() and not summer:
        rows = [r for r in rows if season.on(r["off"])]
    hist = sqlite3.connect(hist_path, timeout=60)
    gb = {r for r, in hist.execute("SELECT race_id FROM races2 WHERE region=? AND date >= ?" + ("" if hcap else NO_HUNTERS), (region, START))}
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    rows = [r for r in rows if r["race_id"] in gb]
    races: dict = {}
    for i, r in enumerate(rows, 1):
        if i % 2000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        k = (r["race_id"], r["horse_id"])
        got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
        if not got and old:
            got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", k).fetchone()
        try:
            t = datetime.fromisoformat(str(r["off"]))
        except ValueError:
            t = None
        now, first, late = {}, {}, 0.0
        if got and t and t.tzinfo:
            odds = json.loads(zlib.decompress(got[0]))
            now, first = book(odds, night(t))
            end, _f = book(odds, t - timedelta(minutes=10))
            same = [p for b, p in end.items() if b in now]  # the same bookies near the off: only used to spot non-runners
            late = 1 / np.mean([1 / p for p in same]) if same else 0.0
        races.setdefault(r["race_id"], []).append(dict(course=str(r["course"]), horse=r["horse_id"], field=r["field"], bsp=r["bsp"], won=r["won"], now=now,
                                                       first=first, late=late, facts=[float(x) for x in facts(r)], day=str(r["off"])[:10], cls=r["cls"]))
    raw.close()
    hist.close()
    return races


def guess(d: dict, held: np.ndarray, with_form: bool = True) -> tuple[np.ndarray, list]:
    """Our SP for every horse, learnt on the other half of the tracks only."""
    X = np.column_stack([d["X"], d["F"]]) if with_form else d["X"]
    y = np.minimum(d["fair"] / d["bsp"], CAP)
    out, coef = np.zeros(len(y)), []
    for fit, use in ((~held, held), (held, ~held)):
        c, y0, mu, sd = ridge(X[fit], y[fit])
        out[use] = np.clip(y0 + ((X[use] - mu) / sd) @ c, 0.3, 3.0)
        coef.append(c)
    return np.maximum(d["fair"] / out, 1.01), coef


def value(price: np.ndarray, bsp: np.ndarray) -> np.ndarray:
    """What £1 at a bookie price is worth if SP is the true price. One freak move counts as 3x at most."""
    return np.minimum(price / bsp, CAP) - 1


def report(d: dict, why: dict) -> str:
    n = len(d["bsp"])
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if n < 500 or min(held.sum(), (~held).sum()) < 200:
        return f"Only {n} horses with full night-before prices - not enough. Left out: {why}"
    bsp, best, race = d["bsp"], d["best"], d["race"]
    sp, coef = guess(d, held)
    plain, _c = guess(d, held, with_form=False)
    small = d["fair"] <= MAXP
    v = value(best, bsp)

    def half(x, q):
        return f"{x[q].mean():+.1%} (give or take {give_take(x[q], race[q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"

    def row(lab, m, p=best):
        x = value(p, bsp)
        s = f"  {lab}\n     worth: test {half(x, m & ~held)} · held-back {half(x, m & held)}"
        if m.any():
            s += (f"\n     went off shorter than you took {(bsp[m] < p[m]).mean():.0%} · middle price {np.median(p[m]):.1f} -> SP {np.median(bsp[m]):.1f} · "
                  f"{int(d['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected · actual profit {np.where(d['won'][m], p[m] - 1, -1).mean():+.1%}")
        return s

    def off(p):
        return f"typically {np.exp(np.median(np.abs(np.log(p[small] / bsp[small])))) - 1:.0%} out"
    out = ["GUESS BETFAIR SP THE NIGHT BEFORE, BACK WHAT'S WELL ABOVE IT - GB handicap hurdles and chases, 6pm the night before · 'worth' = "
           "the bookie price against Betfair SP (over 0 = a good bet)",
           f"  {n} horses in {len(set(race))} races · left out: " + (", ".join(f"{k} {x} races" for k, x in why.items()) or "none"),
           "\n1. HOW CLOSE IS OUR GUESS TO THE REAL SP? (20/1 or shorter; each half guessed from the other)",
           f"  average bookie price: {off(d['avg'])}", f"  ... with their margin taken out: {off(d['fair'])}",
           f"  our guess, from prices only: {off(plain)}", f"  OUR GUESS, prices + form: {off(sp)}",
           "  is it level? when we say ... the real SP averages:"]
    for lo, hi in ((1, 4), (4, 7), (7, 11), (11, 16), (16, 26)):
        m = (sp >= lo) & (sp < hi)
        if m.sum() >= 30:
            out.append(f"     {lo}.0 to {hi}.0: we say {1 / np.mean(1 / sp[m]):.1f}, it was {1 / np.mean(1 / bsp[m]):.1f} (n{int(m.sum())})")
    ok = best <= MAXP
    gap = best / sp
    J = ok & (gap >= EDGE)
    out += ["\n2. BACKING AT THE BEST BOOKIE PRICE, 6pm the night before, 20/1 or shorter", row("EVERY HORSE", ok)]
    for lab, m in (("best price BELOW our SP", gap < 1), ("0-5% above", (gap >= 1) & (gap < 1.05)), ("5-10% above", (gap >= 1.05) & (gap < 1.10)),
                   ("10-20% above", (gap >= 1.10) & (gap < 1.20)), ("20%+ above", gap >= 1.20)):
        out.append(row(lab, m & ok))
    out.append(row("JUDGED: 10%+ above our SP", J))
    out.append("\n3. EACH BOOKIE ON ITS OWN - its price 10%+ above our SP, 20/1 or shorter (not judged)")
    names = Counter(b for x in d["now"] for b in x)
    tab = []
    for b, c in names.items():
        p = np.array([x.get(b, 0.0) for x in d["now"]])
        m = (p > 1) & (p <= MAXP) & (p >= EDGE * sp)
        al = (p > 1) & (p <= MAXP)
        if c >= 200:
            tab.append((int(m.sum()), f"  {b}: {int(m.sum())} bets of {int(al.sum())} · worth: " + (
                f"test {half(value(np.maximum(p, 1.01), bsp), m & ~held)} · held-back {half(value(np.maximum(p, 1.01), bsp), m & held)}" if m.any() else "-")
                + f" · every horse {value(p[al], bsp[al]).mean():+.1%}"))
    out += [t for _n, t in sorted(tab, key=lambda x: -x[0])]
    names_ = PRICES + FACTS
    same = np.sign(coef[0]) == np.sign(coef[1])
    size = np.minimum(np.abs(coef[0]), np.abs(coef[1])) * same
    out.append("\nWHAT MOVES OUR GUESS MOST (both halves agree): " + (" · ".join(
        f"{names_[k]} ({'shorter' if coef[0][k] > 0 else 'bigger'} SP)" for k in np.argsort(-size)[:8] if same[k]) or "nothing"))
    out.append("\nJUDGED:")
    a, b = J & ~held, J & held
    if min(a.sum(), b.sum()) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({int(a.sum())} test, {int(b.sum())} held-back; needs {MIN_N} on each)")
    else:
        good = [v[q].mean() > give_take(v[q], race[q]) for q in (a, b)]
        out.append("  " + ("PASSED" if all(good) else "FAILED") + " · worth over 0 by more than the give or take: " + " · ".join(
            f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), good)))
    return "\n".join(out)
