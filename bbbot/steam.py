"""Follow the steam (16 Dec 2026): back horses whose Betfair price is ALREADY shortening, 30-60 min before the off.

Found first on Class 4/5 handicap hurdles (flr section 5): shortened 20%+ from 60 to 30 min -> +11.8% at the 30-min
price over 11 years. This checks it on EVERY GB/IRE win market in Betfair's 1-minute history (2016-26), by race
type, by year, held-out 2025-26, and with a one-tick-worse price (what you'd more likely get on a steamer).
Prices are the last trade at that time, no more than 15 min stale. Commission 2% on winnings.
"""
from __future__ import annotations

import os as _os
import time
from datetime import date

import numpy as np

from .bftest import _norm
from .factors import code

COMM = 0.02
LADDER = ((2, .01), (3, .02), (4, .05), (6, .1), (10, .2), (20, .5), (30, 1), (50, 2), (100, 5), (1001, 10))


def tick_down(p: np.ndarray) -> np.ndarray:
    """One Betfair tick shorter (worse for a backer)."""
    out = p.copy()
    for hi, step in reversed(LADDER):
        out = np.where(p <= hi, p - step, out)
    return np.maximum(out, 1.01)


def load(db, horse_names: dict) -> dict:
    kind = {}
    sps = {}  # bookmakers' starting price (SP) - the bookie price at the off
    try:
        q = ("SELECT ra.date, ra.type, ra.hcap, ra.cls, ru.horse_id, ru.horse, ra.region, ru.sp FROM runs ru"
             " JOIN races2 ra USING(race_id) WHERE ra.date >= '2016-01-01'")
        for d, typ, hcap, cls, hid, horse, region, sp in db.execute(q):
            nm = horse_names.get(hid) or _norm(horse)
            if nm:
                c = code(str(typ or ""))
                k = {"F": "Flat", "H": "Hurdle", "C": "Chase", "B": "Bumper"}[c]
                if c in "FHC":
                    k += " handicap" if hcap else " non-handicap"
                if k == "Hurdle handicap":  # split it: where the first finding came from (GB Class 4/5) vs the rest
                    cl = str(cls or "")
                    k += (" IRE" if str(region or "").upper() == "IRE" else
                          " GB Class 4/5" if cl.startswith(("Class 4", "Class 5")) else
                          " GB Class 1-3" if cl.startswith(("Class 1", "Class 2", "Class 3")) else " GB other")
                kind[(d[:10], nm)] = k
                if sp and sp > 1:
                    sps[(d[:10], nm)] = sp
    except Exception:  # noqa: BLE001 - factor index not built: no race types
        pass
    # Harry: money for a horse with NO FORM can't come from tipsters. Runs before this one (all codes) + days off.
    form = {}
    try:
        q = ("SELECT d, hid, horse, n, pd FROM (SELECT ra.date AS d, ru.horse_id AS hid, ru.horse AS horse,"
             " ROW_NUMBER() OVER w - 1 AS n, LAG(ra.date) OVER w AS pd FROM runs ru JOIN races2 ra USING(race_id)"
             " WHERE ru.horse_id IS NOT NULL WINDOW w AS (PARTITION BY ru.horse_id ORDER BY ra.date, ra.off))"
             " WHERE d >= '2016-01-01'")
        for d, hid, horse, n_, pd in db.execute(q):
            nm = horse_names.get(hid) or _norm(horse)
            if nm:
                gap = (date.fromisoformat(d[:10]) - date.fromisoformat(pd[:10])).days if pd else -1
                form[(d[:10], nm)] = (int(n_), gap)
    except Exception:  # noqa: BLE001
        pass
    cols = {k: [] for k in ("mkt", "day", "won", "bsp", "p10", "p60", "p30", "kind", "nrun", "gap", "pm10", "sp", "p1", "p2", "name")}
    late = {}
    try:  # last traded 1 / 2 min before the race ACTUALLY went in-play (bfhistdl --late)
        for mid, sel, p1, a1, p2, a2 in db.execute("SELECT market_id, sel, p1, a1, p2, a2 FROM bflate"):
            late[(mid, sel)] = (p1 if p1 and a1 is not None and a1 <= 1 else 0.0,
                                p2 if p2 and a2 is not None and a2 <= 2 else 0.0)
    except Exception:  # noqa: BLE001 - not downloaded
        pass
    for mid, sel, d, nm, bsp, won, p10, a10, p60, a60, p30, a30, pm10, am10 in db.execute(
            "SELECT market_id, sel, day, name, bsp, won, p10am, a10am, p60, a60, p30, a30, p10, a10 FROM bfhist"
            " WHERE day >= '2016-01-01' AND won >= 0 ORDER BY market_id"):
        cols["mkt"].append(mid)
        cols["day"].append(int(d.replace("-", "")))
        cols["won"].append(int(won or 0))
        cols["bsp"].append(bsp or 0.0)
        cols["p10"].append(p10 if p10 and a10 is not None and a10 <= 60 else 0.0)
        cols["p60"].append(p60 if p60 and a60 is not None and a60 <= 15 else 0.0)
        cols["p30"].append(p30 if p30 and a30 is not None and a30 <= 15 else 0.0)
        cols["pm10"].append(pm10 if pm10 and am10 is not None and am10 <= 5 else 0.0)  # 10 min before the off
        cols["kind"].append(kind.get((d, _norm(nm)), "unknown"))
        cols["name"].append(_norm(nm))
        cols["sp"].append(sps.get((d, _norm(nm)), 0.0))
        lp = late.get((mid, sel), (0.0, 0.0))
        cols["p1"].append(lp[0])
        cols["p2"].append(lp[1])
        f = form.get((d, _norm(nm)), (-1, -1))
        cols["nrun"].append(f[0])
        cols["gap"].append(f[1])
    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return 0.0
    o = {k: (np.array(v) if k in ("mkt", "kind", "name") else np.array([num(x) for x in v], dtype=float))
         for k, v in cols.items()}
    o["day"] = o["day"].astype(np.int64)
    o["nrun"] = o["nrun"].astype(np.int64)
    o["gap"] = o["gap"].astype(np.int64)
    import os as _os
    if _os.environ.get("BB_PRICE") == "10am":  # Harry 20 Dec: run any rule test on the 10am-on-the-day price instead
        o["p30"] = o["p10"].copy()
    return o


def _median_at(odds: list, when) -> float | None:
    from datetime import datetime

    from .history import is_exchange
    from .oddshist import _dec
    ps = []
    for b in odds:
        if is_exchange(b.get("bookmaker")):
            continue
        cands = []
        for h in b.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p and t <= when:
                cands.append((t, p))
        if cands:
            ps.append(max(cands)[1])
    return float(np.median(ps)) if len(ps) >= 3 else None


def bookies_same_time(db, horse_names: dict, o: dict, ln) -> list[str]:
    """Harry's idea done HONESTLY: the bookies' price and Betfair's price at the SAME moment (60 / 30 / 10 min before
    the off), from the Racing API bookmaker price history (core-angle horses + a 1-in-15 sample of NH runners, from
    Mar 2025). Bet at Betfair's price at that moment."""
    import json
    import zlib
    from datetime import datetime, timedelta

    from .oddshist import price_at
    try:
        raws = db.execute("SELECT race_id, horse_id, raw FROM odds_raw").fetchall()
    except Exception:  # noqa: BLE001
        return ["   (no bookmaker price history - odds_raw empty)"]
    offs = {}
    for rid, d, off in db.execute("SELECT race_id, date, off FROM races2 WHERE date >= '2025-03-01'"):
        try:
            offs[rid] = (d[:10], datetime.fromisoformat(off))
        except (TypeError, ValueError):
            pass
    names = {}
    for rid, hid, horse in db.execute("SELECT r.race_id, r.horse_id, r.horse FROM runs r JOIN races2 ra"
                                      " USING(race_id) WHERE ra.date >= '2025-03-01'"):
        names[(rid, hid)] = horse_names.get(hid) or _norm(horse)
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    T = {60: o["p60"], 30: o["p30"], 10: o["pm10"]}
    rows = []
    for rid, hid, raw in raws:
        if rid not in offs:
            continue
        d, off = offs[rid]
        i = idx.get((int(d.replace("-", "")), names.get((rid, hid)) or ""))
        if i is None:
            continue
        try:
            odds = json.loads(zlib.decompress(raw))
        except Exception:  # noqa: BLE001
            continue
        for t, arr in T.items():
            at = off - timedelta(minutes=t)
            rows.append((i, t, price_at(odds, at) or 0.0, _median_at(odds, at) or 0.0, arr[i]))
    if not rows:
        return ["   (bookmaker price history didn't match any Betfair runners)"]
    R = np.array(rows, dtype=float)
    n = len(o["won"])
    out = [f"  BOOKIES vs BETFAIR AT THE SAME MOMENT (honest - nothing from the future) · {len(raws):,} runners with "
           f"bookie price history (from Mar 2025), {len(set(R[:, 0].astype(int))):,} matched to Betfair · bet at "
           "Betfair's price then, 3/1-20/1:"]
    for t in (60, 30, 10):
        sel = R[R[:, 1] == t]
        bf = sel[:, 4]
        for col, cname in ((2, "BEST bookie"), (3, "MEDIAN bookie")):
            bk = sel[:, col]
            ok = (bk > 1) & (bf >= 4) & (bf <= 21)
            r = np.where(ok, bf / np.where(bk > 1, bk, 1), 0)
            out.append(f"   {t} min before, Betfair vs {cname} price:")
            price = np.zeros(n)
            for lab, m in (("every runner", ok), ("Betfair 50%+ bigger", ok & (r >= 1.5)),
                           ("Betfair 25-50% bigger", ok & (r >= 1.25) & (r < 1.5)),
                           ("Betfair 10-25% bigger", ok & (r >= 1.1) & (r < 1.25)),
                           ("about the SAME (within 10%)", ok & (r >= 0.9) & (r < 1.1)),
                           ("Betfair SHORTER than bookies", ok & (r < 0.9))):
                mask = np.zeros(n, bool)
                ii = sel[m, 0].astype(int)
                mask[ii] = True
                price[ii] = sel[m, 4]
                out.append(ln(mask, lab, price.copy()))
    return out


def run(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = load(hist.db, horse_names)
    n = len(o["won"])
    if not n:
        return "STEAM: no Betfair 1-minute history (run bfhistdl)"
    y, p10, p60, p30 = o["won"].astype(float), o["p10"], o["p60"], o["p30"]
    yr, mon = o["day"] // 10000, o["day"] // 100
    s60 = np.where((p60 > 1) & (p30 > 1), p60 / np.where(p30 > 1, p30, 1), 0.0)
    s10 = np.where((p10 > 1) & (p60 > 1), p10 / np.where(p60 > 1, p60, 1), 0.0)
    # market chance at 30 min, margin removed, only where every runner in the market has a 30-min price
    mk = o["mkt"]
    st = np.flatnonzero(np.r_[True, mk[1:] != mk[:-1]])
    sz = np.diff(np.append(st, n))
    allp = np.minimum.reduceat((p30 > 1).astype(int), st).astype(bool)
    inv = np.where(p30 > 1, 1 / np.where(p30 > 1, p30, 1), 0)
    tot = np.add.reduceat(inv, st)
    q30 = np.where(np.repeat(allp, sz), inv / np.repeat(np.where(tot > 0, tot, 1), sz), np.nan)

    def pl(m, price):
        return np.where(y[m] > 0, (price[m] - 1) * (1 - COMM), -1.0)

    def ln(m, lab, price=p30, years=False):
        if LOCK_YEAR:
            m = m & ((yr == LOCK_YEAR) if FINAL else (yr < LOCK_YEAR))
        k = int(m.sum())
        if k < 100:
            return f"    {lab:42} n{k} (too few)"
        r = pl(m, price)
        r1 = pl(m, tick_down(price))
        ok = m & ~np.isnan(q30)
        ae = f"A/E {y[ok].sum() / q30[ok].sum():.2f} · " if ok.sum() >= 100 and price is p30 else ""
        yrs = sorted(set(yr[m]))
        up = sum(1 for yy in yrs if r[yr[m] == yy].sum() > 0)
        mons = sorted(set(mon[m]))
        upm = sum(1 for mm in mons if r[mon[m] == mm].sum() > 0)
        hold = m & (yr >= 2025)
        h = f" · 2025-26 {pl(hold, price).mean():+.1%} (n{int(hold.sum())})" if hold.sum() >= 50 and not LOCK_YEAR else ""
        s = (f"    {lab:42} n{k:<7} {ae}ROI {r.mean():+.1%} · 1 tick worse {r1.mean():+.1%} · winning years "
             f"{up}/{len(yrs)} · months {upm}/{len(mons)}{h}")
        if years:
            s += "\n      by year: " + " | ".join(f"{yy} {r[yr[m] == yy].mean():+.0%}" for yy in yrs)
        return s
    b30 = (p30 >= 4) & (p30 <= 21)
    b60 = (p60 >= 4) & (p60 <= 21)
    out = [f"FOLLOW THE STEAM · every GB/IRE win market on Betfair 2016-26 · {n:,} runners in {len(st):,} markets · "
           f"race type known for {np.mean(o['kind'] != 'unknown'):.0%}",
           "  BET AT 30 MIN (3/1-20/1 at 30 min), move = 60 -> 30 min:",
           ln(b30 & (s60 > 0), "every runner (baseline)"),
           ln(b30 & (s60 >= 1.10), "shortened 10%+"),
           ln(b30 & (s60 >= 1.20), "shortened 20%+", years=True),
           ln(b30 & (s60 >= 1.30), "shortened 30%+"),
           ln(b30 & (s60 > 0) & (s60 <= 1 / 1.2), "drifted 20%+"),
           ln(b30 & (s60 >= 1.10) & (s10 >= 1.15), "steady steamer (10am->60 15%+ AND 60->30 10%+)", years=True),
           "  BET AT 60 MIN (3/1-20/1 at 60 min), move = 10am -> 60 min:",
           ln(b60 & (s10 > 0), "every runner (baseline)", p60),
           ln(b60 & (s10 >= 1.15), "shortened 15%+ since 10am", p60),
           ln(b60 & (s10 >= 1.30), "shortened 30%+ since 10am", p60, years=True),
           ln(b60 & (s10 > 0) & (s10 <= 1 / 1.3), "drifted 30%+ since 10am", p60),
           "  SHORTENED 20%+ (60 -> 30), BY RACE TYPE (bet at 30 min):"]
    for k in sorted(set(o["kind"])):
        m = o["kind"] == k
        out.append(ln(b30 & (s60 > 0) & m, f"{k} - baseline"))
        out.append(ln(b30 & (s60 >= 1.20) & m, f"{k} - shortened 20%+"))
    hh = np.char.startswith(o["kind"].astype(str), "Hurdle handicap")
    fresh = hh & (o["kind"] != "Hurdle handicap GB Class 4/5")
    out.append("  HURDLE HANDICAPS NOT IN THE FIRST TEST (GB Class 1-3, other GB, Ireland) - the independent check:")
    out.append(ln(b30 & (s60 > 0) & fresh, "baseline"))
    for th in (1.10, 1.15, 1.20, 1.30):
        out.append(ln(b30 & (s60 >= th) & fresh, f"shortened {th - 1:.0%}+", years=th == 1.20))
    # ---- MORE BETS? (Harry: 1 a day isn't enough) - other thresholds, prices and timings, race type by race type
    pm10 = o["pm10"]
    s3010 = np.where((p30 > 1) & (pm10 > 1), p30 / np.where(pm10 > 1, pm10, 1), 0.0)
    s1030 = np.where((p10 > 1) & (p30 > 1), p10 / np.where(p30 > 1, p30, 1), 0.0)
    b10 = (pm10 >= 4) & (pm10 <= 21)
    hh = np.char.startswith(o["kind"].astype(str), "Hurdle handicap")
    out.append("  MORE BETS? - other move sizes, prices and timings (3/1-20/1 unless said):")
    for lab, mask in (("HURDLE HANDICAPS", hh), ("CHASE HANDICAPS", o["kind"] == "Chase handicap"),
                      ("FLAT HANDICAPS", o["kind"] == "Flat handicap"), ("BUMPERS", o["kind"] == "Bumper"),
                      ("HURDLE NON-HANDICAPS", o["kind"] == "Hurdle non-handicap")):
        out.append(f"   {lab}:")
        for th in (1.15, 1.20, 1.25):
            out.append(ln(b30 & mask & (s60 >= th), f"60->30 shortened {th - 1:.0%}+, bet at 30",
                          years=th == 1.20 and lab == "HURDLE HANDICAPS"))
        out.append(ln((p30 >= 2) & (p30 < 4) & mask & (s60 >= 1.20), "60->30 20%+, evens-3/1, bet at 30"))
        out.append(ln((p30 > 21) & (p30 <= 34) & mask & (s60 >= 1.20), "60->30 20%+, 20/1-33/1, bet at 30"))
        out.append(ln(b30 & mask & (s1030 >= 1.25), "10am->30 shortened 25%+, bet at 30"))
        out.append(ln(b10 & mask & (s3010 >= 1.15), "30->10 shortened 15%+, bet at 10 min", pm10))
        out.append(ln(b10 & mask & (s3010 >= 1.25), "30->10 shortened 25%+, bet at 10 min", pm10))
    # ---- Harry: BOOKIES vs EXCHANGE AT THE OFF - what happens when Betfair's price is close to the bookies' SP?
    sp, bsp = o["sp"], o["bsp"]
    okb = (sp > 1) & (bsp > 1)
    ratio = np.where(okb, bsp / np.where(okb, sp, 1), 0.0)
    bb = okb & (bsp >= 4) & (bsp <= 21)
    out.append(f"  BOOKIES (SP) vs BETFAIR (BSP) AT THE OFF - bet at BSP, 3/1-20/1 BSP (SP known for {np.mean(okb):.0%}):")
    out.append("   (both are set at the off, so live you'd compare the bookies' price with Betfair 1-2 min before)")
    bands = ((0, 0.9, "Betfair SHORTER than the bookies"), (0.9, 1.05, "about the SAME as the bookies"),
             (1.05, 1.2, "Betfair 5-20% bigger"), (1.2, 1.5, "Betfair 20-50% bigger (normal-ish)"),
             (1.5, 99, "Betfair 50%+ bigger"))
    for lab, mask in (("ALL RACES", np.ones(n, bool)), ("HURDLE HANDICAPS", hh),
                      ("CHASE HANDICAPS", o["kind"] == "Chase handicap"), ("FLAT HANDICAPS", o["kind"] == "Flat handicap"),
                      ("NON-HANDICAPS (all codes)", np.char.find(o["kind"].astype(str), "non-handicap") >= 0)):
        out.append(f"   {lab}:")
        out.append(ln(bb & mask, "every runner", bsp))
        for lo, hi, bl in bands:
            out.append(ln(bb & mask & (ratio >= lo) & (ratio < hi), bl, bsp))
    # the FAIR version: pick on Betfair's price 10 / 30 min before the off vs the bookies' SP, and bet at THAT
    # Betfair price (BSP isn't known when you bet). Live you'd use the bookies' price at that moment.
    out.append("   FAIR VERSION - Betfair 10 / 30 min out vs bookies' SP, bet at that Betfair price (3/1-20/1):")
    for lab, mask in (("HURDLE HANDICAPS", hh), ("CHASE HANDICAPS", o["kind"] == "Chase handicap"),
                      ("FLAT HANDICAPS", o["kind"] == "Flat handicap"), ("ALL RACES", np.ones(n, bool))):
        out.append(f"   {lab}:")
        for px_, nm_ in ((pm10, "10 min"), (p30, "30 min")):
            ok = (sp > 1) & (px_ >= 4) & (px_ <= 21) & mask
            r_ = np.where(ok, px_ / np.where(sp > 1, sp, 1), 0)
            out.append(ln(ok & (r_ >= 1.5), f"Betfair {nm_} 50%+ bigger than SP", px_))
            out.append(ln(ok & (r_ >= 1.3) & (r_ < 1.5), f"Betfair {nm_} 30-50% bigger than SP", px_))
            out.append(ln(ok & (r_ < 1.05), f"Betfair {nm_} same/shorter than SP", px_))
    p1, p2 = o["p1"], o["p2"]
    out.append(f"   !! the 10/30-min version LEAKS: SP is set at the off, so 'Betfair 30-min much bigger than SP' mostly "
               f"means 'got backed AFTER 30 min' - future info. Closest honest check: Betfair 1-2 min before the "
               f"actual off vs SP (late prices for {np.mean(p1 > 1):.0%} of runners):")
    for lab, mask in (("HURDLE HANDICAPS", hh), ("CHASE HANDICAPS", o["kind"] == "Chase handicap"),
                      ("FLAT HANDICAPS", o["kind"] == "Flat handicap"), ("ALL RACES", np.ones(n, bool))):
        out.append(f"   {lab}:")
        for px_, nm_ in ((p2, "2 min"), (p1, "1 min")):
            ok = (sp > 1) & (px_ >= 4) & (px_ <= 21) & mask
            r_ = np.where(ok, px_ / np.where(sp > 1, sp, 1), 0)
            out.append(ln(ok, f"every runner, bet at {nm_}", px_))
            out.append(ln(ok & (r_ >= 1.5), f"Betfair {nm_} 50%+ bigger than SP", px_))
            out.append(ln(ok & (r_ >= 1.3) & (r_ < 1.5), f"Betfair {nm_} 30-50% bigger than SP", px_))
            out.append(ln(ok & (r_ < 1.05), f"Betfair {nm_} same/shorter than SP", px_))
    out += bookies_same_time(hist.db, horse_names, o, ln)
    st20 = hh & b30 & (s60 >= 1.20)
    gap50 = hh & b30 & (sp > 1) & (p30 / np.where(sp > 1, sp, 1) >= 1.5)
    out.append("   HURDLE HANDICAPS - the two signals together (bet at 30 min):")
    out.append(ln(st20 & ~gap50, "steamer 20%+ only", p30))
    out.append(ln(gap50 & ~st20, "Betfair 50%+ over SP only", p30))
    out.append(ln(st20 & gap50, "BOTH", p30))
    out.append("   ALL RACES, Betfair about the same as / shorter than the bookies, by BSP price:")
    for lo, hi, lab in ((1.5, 4, "evens-3/1"), (4, 8, "3/1-7/1"), (8, 13, "7/1-12/1"), (13, 21, "12/1-20/1"),
                        (21, 51, "20/1-50/1")):
        out.append(ln(okb & (bsp >= lo) & (bsp < hi) & (ratio < 1.05), lab, bsp))
    nr, gap = o["nrun"], o["gap"]
    wide = (p30 >= 4) & (p30 <= 51)  # unraced horses are often big prices: 3/1-50/1 here
    out.append(f"  NO FORM - money a tipster can't explain (bet at 30 min, 3/1-50/1; runs known for "
               f"{np.mean(nr >= 0):.0%}):")
    for lab, m in (("DEBUT (never run)", nr == 0), ("1-2 runs before", (nr >= 1) & (nr <= 2)),
                   ("3+ runs (exposed - for contrast)", nr >= 3),
                   ("back after a year+ off", gap >= 365)):
        out.append(ln(wide & (s60 > 0) & m, f"{lab} - baseline"))
        out.append(ln(wide & (s60 >= 1.20) & m, f"{lab} - shortened 20%+"))
        out.append(ln(wide & (s60 >= 1.40) & m, f"{lab} - shortened 40%+"))
    out.append("  DEBUT, shortened 20%+, by race type:")
    for k in sorted(set(o["kind"][nr == 0])):
        m = (nr == 0) & (o["kind"] == k)
        out.append(ln(wide & (s60 >= 1.20) & m, f"debut {k}"))
    out.append("  DEBUT, shortened 20%+, by price at 30 min:")
    for lo, hi, lab in ((1.5, 4, "evens-3/1"), (4, 8, "3/1-7/1"), (8, 13, "7/1-12/1"), (13, 21, "12/1-20/1"),
                        (21, 51, "20/1-50/1"), (51, 1001, "50/1+")):
        out.append(ln((p30 >= lo) & (p30 < hi) & (s60 >= 1.20) & (nr == 0), lab))
    out.append("  SHORTENED 20%+ (60 -> 30), BY PRICE AT 30 MIN:")
    for lo, hi, lab in ((1.5, 4, "evens-3/1"), (4, 8, "3/1-7/1"), (8, 13, "7/1-12/1"), (13, 21, "12/1-20/1"),
                        (21, 51, "20/1-50/1")):
        out.append(ln((p30 >= lo) & (p30 < hi) & (s60 >= 1.20), lab))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


# Harry 21 Dec "from now we get serious": 2026 is LOCKED. Every report line leaves it out while an idea is being built;
# BB_FINAL=1 shows 2026 ONLY, once per idea (logged - a second opening is flagged as not counting).
LOCK_YEAR = 0 if _os.environ.get("BB_LOCK") == "off" else 2026
FINAL = _os.environ.get("BB_FINAL") == "1"


def reporter(o: dict):
    """The standard one-rule report on the steam.load() arrays: ln(mask, label, price=30-min price)."""
    n = len(o["won"])
    y, p30 = o["won"].astype(float), o["p30"]
    yr, mon = o["day"] // 10000, o["day"] // 100
    mk = o["mkt"]
    st = np.flatnonzero(np.r_[True, mk[1:] != mk[:-1]])
    sz = np.diff(np.append(st, n))
    allp = np.minimum.reduceat((p30 > 1).astype(int), st).astype(bool)
    inv = np.where(p30 > 1, 1 / np.where(p30 > 1, p30, 1), 0)
    tot = np.add.reduceat(inv, st)
    q30 = np.where(np.repeat(allp, sz), inv / np.repeat(np.where(tot > 0, tot, 1), sz), np.nan)

    def pl(m, price):
        return np.where(y[m] > 0, (price[m] - 1) * (1 - COMM), -1.0)

    def ln(m, lab, price=p30, years=False, minn=100):
        if LOCK_YEAR:  # Harry 21 Dec: the locked year never shows in development; --final shows ONLY it
            m = m & ((yr == LOCK_YEAR) if FINAL else (yr < LOCK_YEAR))
        k = int(m.sum())
        if k < minn:
            return f"    {lab:46} n{k} (too few)"
        r = pl(m, price)
        r1 = pl(m, tick_down(price))
        ok = m & ~np.isnan(q30)
        ae = f"A/E {y[ok].sum() / q30[ok].sum():.2f} · " if ok.sum() >= 100 and price is p30 else ""
        yrs = sorted(set(yr[m]))
        up = sum(1 for yy in yrs if r[yr[m] == yy].sum() > 0)
        mons = sorted(set(mon[m]))
        upm = sum(1 for mm in mons if r[mon[m] == mm].sum() > 0)
        hold = m & (yr >= 2025)
        h = f" · 2025-26 {pl(hold, price).mean():+.1%} (n{int(hold.sum())})" if hold.sum() >= 50 and not LOCK_YEAR else ""
        bs = o.get("bsp")
        clv = ""
        if bs is not None:  # Harry 21 Dec: closing line value - the price taken v Betfair SP
            cm = m & (np.asarray(bs) > 1) & (price > 1)
            if cm.sum() >= 20:
                lr = np.log(price[cm] / np.asarray(bs)[cm])
                clv = f" · CLV v BSP {np.exp(lr.mean()) - 1:+.1%}, beat BSP {(lr > 0).mean():.0%}"
        s = (f"    {lab:46} n{k:<7} {ae}ROI {r.mean():+.1%} · 1 tick worse {r1.mean():+.1%} · winning years "
             f"{up}/{len(yrs)} · months {upm}/{len(mons)}{h}{clv}")
        if years:
            s += "\n      by year: " + " | ".join(f"{yy} {r[yr[m] == yy].mean():+.0%}" for yy in yrs)
        return s
    return ln
