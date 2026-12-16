"""Harry's FORM-LINE RATING (16 Dec 2026), tested on GB Class 4/5 handicap hurdles first.

How Harry reads form: 2nd to horse A -> check A's form since -> who did A beat -> check THAT horse ... and so on,
adjusting for the weights (claimers included) each time. Done for every jumps race (GB + IRE, hurdles, chases,
bumpers) since 2016, as of each race day, using only results before that day:

  performance (lb) = weight carried (net of the claim) - lengths beaten x lb-per-length (beaten distance capped 30L)
  performance      = horse ability + race strength  - solved together, so every result ripples through the chain:
                     a race gets stronger when the horses in it go on to run well, and vice versa
  recency          = older runs count less (half-weight after ~8 months), window 2 years

For TODAY's race each runner's ability is read mostly from runs like today's (same code, trip within 4f, same going
side; a jumping-error run counts less). Fallers / pulled-up have no beaten distance and are left out.
'Well in on the form lines' = ability minus today's weight (net of claim), relative to the rest of the field, in lb.

Then the honest tests, picked vs Betfair's near-off price (known before the off), settled at BSP:
  1. is it a real rating? (top-rated win %, accuracy on its own)
  2. does it beat Betfair? market-error model, shrink chosen on 2023 -> 2024 only, walk-forward monthly 2025-26
  3. simple rules (no fitting): back the horse X lb+ well in on the form lines
"""
from __future__ import annotations

import logging
import math
import time
from datetime import date as _date

import numpy as np

from . import valuetest as vt
from .bftest import _norm
from .c45 import COMM, RIDGES, fit_offset
from .factors import code
from .formlines import going_side

log = logging.getLogger(__name__)
WINDOW = 730       # days of results used
TAU = 365.0        # recency: weight exp(-age/TAU)
CAP = 30.0         # beaten distances beyond this tell you nothing
ITERS = 4          # chain passes per day (warm-started from the day before)
START = "2023-01-01"
TEST_FROM = 20250101
BANDS = (-15, -7, -3, 3, 7, 15)


def lb_per_length(dist_f) -> float:
    d = dist_f if dist_f and dist_f > 0 else 20.0
    return float(min(2.5, max(0.8, 24.0 / d)))


def band_of(x) -> str:
    if x is None or not math.isfinite(x):
        return "unrated"
    edges = BANDS
    if x < edges[0]:
        return f"{edges[0]}lb or worse"
    for a, b in zip(edges, edges[1:]):
        if x < b:
            return f"{a:+d} to {b:+d}lb"
    return f"{edges[-1]:+d}lb or better"


def similarity(pc, tc, pdist, tdist, pgo, tgo, err) -> float:
    if pc == tc:
        s = 1.0
    elif {pc, tc} == {"H", "B"}:
        s = 0.6
    else:
        s = 0.5
    if pdist is None or tdist is None or abs(pdist - tdist) > 4:
        s *= 0.6
    if pgo != tgo:
        s *= 0.7
    if err:
        s *= 0.7
    return s


def load(db, horse_names: dict) -> dict:
    """Every GB/IRE jumps run since 2016 as arrays, sorted by date."""
    q = ("SELECT ra.race_id, ra.date, ra.type, ra.hcap, ra.going, ra.dist, ra.cls, ra.region, ru.horse_id, ru.horse,"
         " ru.pos, ru.nf, ru.ovr, ru.wt, ru.claim, ru.rating, ru.err FROM runs ru JOIN races2 ra USING(race_id)"
         " WHERE ra.date >= '2014-06-01' AND ra.region IN ('GB','IRE') AND ru.horse_id IS NOT NULL"
         " ORDER BY ra.date, ra.race_id")
    rid_ix, hid_ix = {}, {}
    cols = {k: [] for k in ("day", "date", "race", "horse", "pos", "ovr", "wt", "claim", "rating", "dist", "err",
                            "hcap", "code", "go", "cls", "region", "name")}
    nanf = float("nan")
    ords: dict = {}
    for rid, d, typ, hcap, going, dist, cls, region, hid, horse, pos, nf, ovr, wt, claim, rating, err in \
            db.execute(q):
        c = code(str(typ or ""))
        if c == "F" or not d:
            continue
        d = d[:10]
        if d not in ords:
            ords[d] = _date.fromisoformat(d).toordinal()
        cols["day"].append(ords[d])
        cols["date"].append(d)
        cols["race"].append(rid_ix.setdefault(rid, len(rid_ix)))
        cols["horse"].append(hid_ix.setdefault(hid, len(hid_ix)))
        fin = pos is not None and not nf
        cols["pos"].append(pos if fin else nanf)
        cols["ovr"].append(0.0 if fin and pos == 1 else (ovr if ovr is not None and fin else nanf))
        cols["wt"].append(wt if wt else nanf)
        cols["claim"].append(claim or 0.0)
        cols["rating"].append(rating if rating else nanf)
        cols["dist"].append(dist if dist else nanf)
        cols["err"].append(int(err or 0))
        cols["hcap"].append(int(hcap or 0))
        cols["code"].append(c)
        cols["go"].append(going_side(going))
        cols["cls"].append(str(cls or ""))
        cols["region"].append(str(region or ""))
        cols["name"].append(horse_names.get(hid) or _norm(horse))
    o = {}
    for k, dt in (("day", np.int32), ("race", np.int32), ("horse", np.int32), ("pos", np.float64),
                  ("ovr", np.float64), ("wt", np.float64), ("claim", np.float64), ("rating", np.float64),
                  ("dist", np.float64), ("err", np.int8), ("hcap", np.int8), ("code", "<U1"), ("go", "<U4"),
                  ("region", "<U3"), ("date", "<U10")):
        o[k] = np.array(cols.pop(k), dtype=dt)
    o["cls"] = np.array(cols.pop("cls"), dtype=object)
    o["name"] = np.array(cols.pop("name"), dtype=object)
    o["fin"] = ~np.isnan(o["pos"]) & ~np.isnan(o["ovr"]) & ~np.isnan(o["wt"])
    o["n_races"], o["n_horses"] = len(rid_ix), len(hid_ix)
    o["race_ids"] = list(rid_ix)  # index -> Racing API race_id
    o["horse_ids"] = list(hid_ix)
    return o


def claim_is_net(o) -> tuple[bool, str]:
    """Is the weight in the data already net of the claimer's allowance? Check it in handicaps: allotted weight
    moves 1lb per 1lb of OR, so a claimer's (weight - top weight) - (OR - top OR) is ~0 if it's the allotted weight
    and ~ -claim if the claim has already been taken off."""
    m = (o["hcap"] == 1) & ~np.isnan(o["wt"]) & ~np.isnan(o["rating"])
    idx = np.flatnonzero(m)
    r = o["race"][idx]
    wmax = np.full(o["n_races"], -1e9)
    rmax = np.full(o["n_races"], -1e9)
    np.maximum.at(wmax, r, o["wt"][idx])
    np.maximum.at(rmax, r, o["rating"][idx])
    dev = (o["wt"][idx] - wmax[r]) - (o["rating"][idx] - rmax[r])
    ok = dev > -15  # leave out the long-handicap horses (out of the weights)
    cl = o["claim"][idx] > 0
    if (cl & ok).sum() < 50:
        return False, "claim check: too few claimer rides - taking weights as allotted"
    d_cl = float(np.median(dev[cl & ok]))
    d_no = float(np.median(dev[~cl & ok]))
    c_med = float(np.median(o["claim"][idx][cl & ok]))
    net = abs(d_cl - d_no + c_med) < abs(d_cl - d_no)
    return net, (f"claim check: claimer rides sit {d_cl - d_no:+.1f}lb vs the handicap (typical claim {c_med:.0f}lb) "
                 f"-> weights are {'already net of the claim' if net else 'allotted; claim taken off'}")


def ratings(o, target_days: list[int], target_by_day: dict) -> dict:
    """{row index of a target runner: (ability for today, effective weight info, n_eff)} solved as of each day."""
    net, _ = claim_is_net(o)
    eff = o["wt"] - (0.0 if net else o["claim"])
    perf = eff - np.array([lb_per_length(x) for x in o["dist"]]) * np.minimum(o["ovr"], CAP)
    perf = np.where(o["fin"], perf, np.nan)
    gm = float(np.nanmean(perf))
    p = perf - gm
    A = np.zeros(o["n_horses"])
    R = np.zeros(o["n_races"])
    day, race, horse = o["day"], o["race"], o["horse"]
    fin_idx = np.flatnonzero(o["fin"])
    fday = day[fin_idx]
    by_horse: dict = {}
    for i in range(len(day)):
        by_horse.setdefault(int(horse[i]), []).append(i)
    out = {}
    for D in target_days:
        lo, hi = np.searchsorted(fday, D - WINDOW), np.searchsorted(fday, D)
        ii = fin_idx[lo:hi]
        if not len(ii):
            continue
        w = np.exp(-(D - day[ii]) / TAU)
        hh, rr, pp = horse[ii], race[ii], p[ii]
        for _ in range(ITERS if D != target_days[0] else 30):
            num = np.bincount(hh, weights=w * (pp - R[rr]), minlength=o["n_horses"])
            den = np.bincount(hh, weights=w, minlength=o["n_horses"])
            A = num / (den + 0.5)
            num = np.bincount(rr, weights=w * (pp - A[hh]), minlength=o["n_races"])
            den = np.bincount(rr, weights=w, minlength=o["n_races"])
            R = num / (den + 0.2)
        for t in target_by_day.get(D, ()):
            hist = [j for j in by_horse.get(int(horse[t]), ()) if D - WINDOW <= day[j] < D and o["fin"][j]]
            if not hist:
                continue
            hj = np.array(hist)
            s = np.array([similarity(o["code"][j], o["code"][t], o["dist"][j] if o["dist"][j] == o["dist"][j] else None,
                                     o["dist"][t] if o["dist"][t] == o["dist"][t] else None, o["go"][j], o["go"][t],
                                     o["err"][j]) for j in hist])
            ww = np.exp(-(D - day[hj]) / TAU) * s
            ab = float((ww * (p[hj] - R[race[hj]])).sum() / (ww.sum() + 0.3))
            out[t] = (ab, float(ww.sum()), len(hist))
    return {"ab": out, "eff": eff, "net": net}


def run(hist, horse_names: dict, at: int | None = None, scope: str = "c45") -> str:
    """at=None: Betfair's pre-off average + BSP (free daily files). at=30: the exchange price 30 minutes before the
    off (Betfair historic 1-minute data, bfhist) - picked AND settled at that price, BSP shown alongside."""
    from .bfsp import ensure as bf_ensure
    t0 = time.time()
    db = hist.db
    bf_ensure(db)
    px = "near-off" if not at else f"{at}-min"
    start = START if not at else "2016-01-01"  # the 1-minute history goes back to 2016: use all of it
    cover = ""
    if not at:
        bf = {(d, _norm(n)): (b, w) for d, n, b, w in db.execute(
            "SELECT date, name, bsp, ppwap FROM bfsp WHERE bsp > 1 AND ppwap > 1 AND date >= ?", (START,))}
    else:
        from .bfhist import _ensure as bh_ensure
        bh_ensure(db)
        col = {30: ("p30", "a30"), 10: ("p10", "a10"), 60: ("p60", "a60")}[at]
        bf = {(d, _norm(n)): (b, w) for d, n, b, w, a in db.execute(
            f"SELECT day, name, bsp, {col[0]}, {col[1]} FROM bfhist WHERE bsp > 1 AND {col[0]} > 1 AND day >= ?",
            (start,)) if a is not None and a <= 15}  # last trade no more than 15 min stale
        lo, hi, nn = db.execute("SELECT MIN(day), MAX(day), COUNT(*) FROM bfhist WHERE day >= ?", (start,)).fetchone()
        cover = f"  Betfair 1-minute history on the server: {lo} to {hi} ({nn:,} runners) · price = last trade {at} min before the off"
    o = load(db, horse_names)
    _net, claim_msg = claim_is_net(o)
    # target: GB Class 4/5 handicap hurdles from 2023, whole races only (every runner on Betfair, one winner, 4+)
    c45 = (o["region"] == "GB") & np.array([c.startswith(("Class 4", "Class 5")) for c in o["cls"]])
    if scope == "hh":  # every GB/IRE handicap hurdle, any class
        tgt = np.flatnonzero((o["date"] >= start) & (o["code"] == "H") & (o["hcap"] == 1))
    else:
        tgt = np.flatnonzero((o["date"] >= start) & (o["code"] == "H") & (o["hcap"] == 1) & c45)
    bsp = np.zeros(len(o["day"]))
    wap = np.zeros(len(o["day"]))
    for i in tgt:
        hit = bf.get((o["date"][i], o["name"][i]))
        if hit:
            bsp[i], wap[i] = hit
    races: dict = {}
    for i in tgt:
        races.setdefault(int(o["race"][i]), []).append(int(i))
    keep = [rs for rs in races.values() if len(rs) >= 4 and all(wap[i] > 1 for i in rs)
            and sum(1 for i in rs if o["pos"][i] == 1) == 1]
    keep.sort(key=lambda rs: (o["day"][rs[0]], o["race"][rs[0]]))
    rows = np.array([i for rs in keep for i in rs], dtype=np.int64)
    if not len(rows):
        return "FORM-LINE RATING: no Class 4/5 handicap hurdles with full Betfair prices found"
    by_day: dict = {}
    for i in rows:
        by_day.setdefault(int(o["day"][i]), []).append(int(i))
    sol = ratings(o, sorted(by_day), by_day)
    ab, eff = sol["ab"], sol["eff"]
    # well in on the form lines = (ability - today's weight) relative to the field's rated runners
    rel = np.full(len(rows), np.nan)
    conf = np.zeros(len(rows))
    rsz = np.array([len(rs) for rs in keep])
    rs_start = np.r_[0, np.cumsum(rsz)[:-1]]
    for k, (a, n) in enumerate(zip(rs_start, rsz)):
        vals = []
        for j in range(a, a + n):
            t = int(rows[j])
            if t in ab and ab[t][1] >= 0.3 and eff[t] == eff[t]:
                vals.append((j, ab[t][0] - eff[t]))  # ability minus today's weight (net of claim)
                conf[j] = ab[t][1]
        if len(vals) >= 2:
            m = np.mean([v for _j, v in vals])
            for j, v in vals:
                rel[j] = v - m
    y = (o["pos"][rows] == 1).astype(float)
    q = 1 / wap[rows]
    q = q / np.repeat(np.add.reduceat(q, rs_start), rsz)
    off = np.log(np.clip(q, 1e-6, 1))
    bs = bsp[rows]
    wp = wap[rows]
    b = wp if at else bs  # settle at the price you'd actually take
    rday = np.array([int(s.replace("-", "")) for s in o["date"][rows]])
    yr = rday // 10000
    mon = rday // 100
    rated = ~np.isnan(rel)
    title = "GB CLASS 4/5 HANDICAP HURDLES" if scope != "hh" else "ALL GB/IRE HANDICAP HURDLES"
    out = [f"FORM-LINE RATING · {title} · market = Betfair {px} · {len(keep):,} whole races, {len(rows):,} runners "
           f"with Betfair prices {start[:4]}-26 · chain built from {len(o['day']):,} GB/IRE jumps runs",
           f"  {claim_msg}",
           *([cover] if cover else []),
           f"  rated on form lines: {rated.mean():.0%} of runners (the rest have no completed run in 2 years)"]
    # ---- 1. is it a real rating?
    top = np.zeros(len(rows), bool)
    fav = np.zeros(len(rows), bool)
    for a, n in zip(rs_start, rsz):
        seg = rel[a:a + n]
        if np.isfinite(seg).any():
            top[a + int(np.nanargmax(seg))] = True
        fav[a + int(np.argmax(q[a:a + n]))] = True
    nr = int(top.sum())
    out.append("  1. IS IT A REAL RATING? (on its own, no prices)")
    out.append(f"    top-rated on form lines won {y[top].mean():.1%} of {nr:,} races · Betfair favourite won "
               f"{y[fav].mean():.1%} · random runner {1 / rsz.mean():.1%}")
    for lab, m in (("top-rated", top), ("top-rated AND 7lb+ clear in", top & (rel >= 7))):
        if m.sum() >= 30:
            out.append(f"    {lab:30} n{int(m.sum()):<5} won {y[m].mean():.1%} · Betfair expected {q[m].mean():.1%} "
                       f"(A/E {y[m].sum() / q[m].sum():.2f})")
    # ---- 2. market-error model: bands of 'well in' x confidence on top of Betfair
    labels = [band_of(x) + (" · lots of form" if c >= 1.5 else " · little form") if np.isfinite(x) else "unrated"
              for x, c in zip(rel, conf)]
    toks = sorted(set(labels))
    tix = {t: k for k, t in enumerate(toks)}
    Xr = np.arange(len(rows))
    Xc = np.array([tix[t] for t in labels])
    T = len(toks)
    race_of_row = np.repeat(np.arange(len(keep)), rsz)
    rstart_day = rday[rs_start]

    def sub(rr_):
        m = np.isin(race_of_row, rr_)
        ii = np.flatnonzero(m)
        starts = np.flatnonzero(np.r_[True, race_of_row[ii][1:] != race_of_row[ii][:-1]])
        return ii, np.arange(len(ii)), Xc[ii], starts
    pre = np.flatnonzero(rstart_day < TEST_FROM)
    cut0 = 20240101 if not at else 20230101  # 30-min: train 2016-22, check 2023-24
    cut = cut0 if (rstart_day[pre] < cut0).sum() >= 300 else (int(np.median(rstart_day[pre])) if len(pre) else 0)
    tr0 = np.flatnonzero(rstart_day < cut)
    va0 = np.flatnonzero((rstart_day >= cut) & (rstart_day < TEST_FROM))
    mkt24 = vt._ll(q[np.isin(race_of_row, va0)], y[np.isin(race_of_row, va0)])
    grid = []
    if len(tr0) and len(va0):
        ii, r1, c1, s1 = sub(tr0)
        jj, r2, c2, s2 = sub(va0)
        for rg in RIDGES:
            w = fit_offset(r1, c1, len(ii), T, y[ii], off[ii], s1, ridge=rg)
            grid.append((rg, vt._ll(vt._softmax_by_race(off[jj] + vt._scores(r2, c2, len(jj), w), s2), y[jj])))
    out.append(f"  2. DOES IT BEAT BETFAIR? market-error model ({T} bands: how well in × how much form)")
    if grid:
        rg_b, ll_b = min(grid, key=lambda g: g[1])
        out.append(f"    tuning (train before {cut // 10000}-{cut // 100 % 100:02d}, check from then to 2025): " + " · ".join(f"shrink {g:g} {v:.5f}" for g, v in grid)
                   + f" · Betfair alone {mkt24:.5f}")
        out.append(f"    LOCKED shrink {rg_b:g}: check period {ll_b:.5f} vs Betfair {mkt24:.5f} "
                   f"({'BEATS' if ll_b < mkt24 else 'does NOT beat'} Betfair)")
    else:
        rg_b = 200.0
    months = sorted({int(x) for x in mon if x >= TEST_FROM // 100})
    p_wf = np.full(len(rows), np.nan)
    for mth in months:
        tr_r = np.flatnonzero(rstart_day < mth * 100 + 1)
        te_r = np.flatnonzero(rstart_day // 100 == mth)
        if len(tr_r) < 300 or not len(te_r):
            continue
        ii, r1, c1, s1 = sub(tr_r)
        w = fit_offset(r1, c1, len(ii), T, y[ii], off[ii], s1, ridge=rg_b)
        jj, r2, c2, s2 = sub(te_r)
        p_wf[jj] = vt._softmax_by_race(off[jj] + vt._scores(r2, c2, len(jj), w), s2)
    test = ~np.isnan(p_wf)
    if test.any():
        out.append(f"    walk-forward 2025-26: {int(test.sum()):,} runners · accuracy (lower = better): Betfair {px} "
                   f"{vt._ll(q[test], y[test]):.5f} · BSP {vt._ll(np.clip(1 / bs[test], 1e-6, .99), y[test]):.5f} · "
                   f"OURS {vt._ll(p_wf[test], y[test]):.5f}")
        w_all = fit_offset(Xr, Xc, len(rows), T, y, off, rs_start, ridge=rg_b)
        cnt = np.bincount(Xc, minlength=T)
        out.append("    what Betfair gets wrong by band (×chance; ~1.00 = priced right):")
        for k in sorted(range(T), key=lambda k: toks[k]):
            out.append(f"      ×{math.exp(w_all[k]):.2f}  {toks[k]:42} (n{cnt[k]}, won {int(y[Xc == k].sum())}, "
                       f"Betfair expected {q[Xc == k].sum():.0f})")

    def line(m, lab):
        k = int(m.sum())
        if k < 30:
            return f"    {lab:34} n{k} (too few)"
        pl = np.where(y[m] > 0, (b[m] - 1) * (1 - COMM), -1.0)
        ys = " | ".join(f"{yy} n{int((m & (yr == yy)).sum())} "
                        f"{np.where(y[m & (yr == yy)] > 0, (b[m & (yr == yy)] - 1) * (1 - COMM), -1.0).mean():+.0%}"
                        for yy in sorted(set(yr[m])) if (m & (yr == yy)).sum() >= 15)
        mons = [np.where(y[m & (mon == mm)] > 0, (b[m & (mon == mm)] - 1) * (1 - COMM), -1.0).sum()
                for mm in sorted(set(mon[m]))]
        up = sum(1 for x in mons if x > 0)
        extra = ""
        if at:
            plb = np.where(y[m] > 0, (bs[m] - 1) * (1 - COMM), -1.0)
            # TRADE: back at the 30-min price, lay the same horse at BSP -> locked profit = price/BSP - 1 per
            # point, whatever wins (commission on a winning trade only)
            tr = wp[m] / bs[m] - 1
            tr = np.where(tr > 0, tr * (1 - COMM), tr)
            extra = (f" · at BSP {plb.mean():+.1%} · shortened by the off {(bs[m] < wp[m]).mean():.0%}"
                     f" · TRADE back {px}/lay BSP {tr.mean():+.2%} per bet (winning months "
                     f"{sum(1 for mm in sorted(set(mon[m])) if tr[mon[m] == mm].sum() > 0)}/{len(set(mon[m]))})")
        return (f"    {lab:34} n{k:<5} won {int(y[m].sum()):<4} A/E {y[m].sum() / q[m].sum():.2f} · ROI at {px} "
                f"{pl.mean():+.1%} ({pl.sum():+.0f}pt) · {ys} · winning months {up}/{len(mons)}{extra}")
    band = (wp >= 4) & (wp <= 21)
    out.append(f"  3. SIMPLE RULES, no fitting (picked on the {px} price 3/1-20/1, settled at {'that price' if at else 'BSP'}):")
    out.append(line(band, "every runner (baseline)"))
    for th in (3, 7, 10, 15):
        out.append(line(band & (rel >= th), f"{th}lb+ well in on form lines"))
    out.append(line(band & top, "top-rated in the race"))
    out.append(line(band & top & (rel >= 7) & (conf >= 1.5), "top-rated, 7lb+ in, lots of form"))
    out.append(line(band & (rel <= -7), "7lb+ WRONG side (avoid?)"))
    if test.any():
        out.append(f"  model bets 2025-26 walk-forward (vs {px} price):")
        for g in (1.05, 1.10, 1.20):
            out.append(line(band & test & (p_wf * wp >= g), f"ours {g - 1:.0%}+ better than {px}"))
    if at:
        out += front_runners(db, o, rows, keep, rs_start, rsz, rel, y, wp, bs, yr, mon, band)
        out += steamers(db, o, rows, rel, y, wp, q, yr, mon)
        if scope == "hh":  # the independent check: races NOT in the first (GB Class 4/5) test
            fresh = ~c45[rows]
            out.append(f"  5b. SAME, ONLY THE RACES NOT IN THE FIRST TEST (GB Class 1-3, other GB, Ireland: "
                       f"{int(fresh.sum()):,} runners)")
            out += steamers(db, o, rows, rel, y, wp, q, yr, mon, only=fresh)[1:]
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def steamers(db, o, rows, rel, y, p30, q30, yr, mon, only=None) -> list[str]:
    """BACKING 30-60 min before the off (Harry's goal). Does the price MOVE so far (10am -> 60 min -> 30 min) tell you
    who'll win more than the 30-min price says? Each bet is struck at the price of the time it's placed."""
    mp = {}
    for d, nm, p10, a10, p60, a60 in db.execute(
            "SELECT day, name, p10am, a10am, p60, a60 FROM bfhist WHERE day >= '2016-01-01' AND p60 > 1"):
        mp[(d, _norm(nm))] = (p10 if p10 and p10 > 1 and a10 is not None and a10 <= 60 else 0.0,
                              p60 if a60 is not None and a60 <= 15 else 0.0)
    p10 = np.zeros(len(rows))
    p60 = np.zeros(len(rows))
    for j, i in enumerate(rows):
        p10[j], p60[j] = mp.get((o["date"][i], o["name"][i]), (0.0, 0.0))
    ok60 = p60 > 1
    ok10 = p10 > 1
    s60 = np.where(ok60, p60 / p30, 1.0)       # >1 = shortened from 60 to 30 min
    s10 = np.where(ok10, p10 / np.where(ok60, p60, p30), 1.0)  # >1 = shortened from 10am to 60 min
    nyrs = len(set(yr))

    def cl(m, lab, price):
        k = int(m.sum())
        if k < 50:
            return f"    {lab:40} n{k} (too few)"
        pl = np.where(y[m] > 0, (price[m] - 1) * (1 - COMM), -1.0)
        yrs = sum(1 for yy in set(yr[m]) if pl[yr[m] == yy].sum() > 0)
        mons = sum(1 for mm in set(mon[m]) if pl[mon[m] == mm].sum() > 0)
        ae = f"A/E {y[m].sum() / q30[m].sum():.2f} · " if price is p30 else ""
        return (f"    {lab:40} n{k:<6} {ae}ROI {pl.mean():+.1%} ({pl.sum():+.0f}pt) · winning years "
                f"{yrs}/{len(set(yr[m]))} · months {mons}/{len(set(mon[m]))}")
    b30 = (p30 >= 4) & (p30 <= 21)
    b60 = ok60 & (p60 >= 4) & (p60 <= 21)
    if only is not None:
        b30, b60 = b30 & only, b60 & only
    well = rel >= 3
    out = [f"  5. BACKING 30-60 MIN OUT - does the price move so far predict the winner? ({nyrs} years; 60-min price "
           f"for {ok60.mean():.0%}, 10am for {ok10.mean():.0%})",
           "   bet at 30 min (move = 60 -> 30 min):",
           cl(b30 & ok60, "every runner with a 60-min price", p30),
           cl(b30 & (s60 >= 1.10), "shortened 10%+ from 60 to 30 min", p30),
           cl(b30 & (s60 >= 1.20), "shortened 20%+", p30),
           cl(b30 & ok60 & (s60 <= 1 / 1.10), "drifted 10%+", p30),
           cl(b30 & ok60 & (s60 <= 1 / 1.20), "drifted 20%+", p30),
           cl(b30 & (s60 >= 1.10) & well, "shortened 10%+ AND 3lb+ well in", p30),
           cl(b30 & ok60 & (s60 <= 1 / 1.10) & well, "drifted 10%+ BUT 3lb+ well in", p30),
           cl(b30 & ok10 & (s10 >= 1.15) & (s60 >= 1.05), "steady steamer (10am->60 AND 60->30)", p30),
           cl(b30 & (s60 >= 1.20) & well, "shortened 20%+ AND 3lb+ well in", p30),
           cl(b30 & (s60 >= 1.20) & (rel >= 7), "shortened 20%+ AND 7lb+ well in", p30),
           cl(b30 & (s60 >= 1.20) & ~(rel >= 0), "shortened 20%+ but NOT well in (0lb or worse)", p30),
           cl(b30 & ok10 & (s10 >= 1.15) & (s60 >= 1.05) & well, "steady steamer AND 3lb+ well in", p30),
           "   bet at 60 min (move = 10am -> 60 min):",
           cl(b60 & ok10, "every runner with a 10am price", p60),
           cl(b60 & (s10 >= 1.15), "shortened 15%+ since 10am", p60),
           cl(b60 & ok10 & (s10 <= 1 / 1.15), "drifted 15%+ since 10am", p60),
           cl(b60 & (s10 >= 1.15) & well, "shortened 15%+ AND 3lb+ well in", p60),
           cl(b60 & ok10 & (s10 <= 1 / 1.15) & well, "drifted 15%+ BUT 3lb+ well in", p60)]
    return out


def _style_map(db, o, rows) -> dict:
    """row -> the horse's usual running style BEFORE the race (F front / P prominent / M mid / H held up)."""
    want = {o["race_ids"][int(o["race"][i])] for i in rows}
    out = {}
    try:
        got = {}
        for rid, hid, st in db.execute("SELECT race_id, horse_id, style FROM pstyle"):
            if rid in want:
                got[(rid, hid)] = st
    except Exception:  # noqa: BLE001 - factorindex not built
        return out
    for i in rows:
        st = got.get((o["race_ids"][int(o["race"][i])], o["horse_ids"][int(o["horse"][i])]))
        if st:
            out[int(i)] = st
    return out


def front_runners(db, o, rows, keep, rs_start, rsz, rel, y, wp, bs, yr, mon, band) -> list[str]:
    """Harry: combine the form line with FRONT RUNNERS.
    TRADE A (2016-26): back at the 30-min price, lay at BSP (locked before the off).
    TRADE B (2023-26, needs Betfair's in-play low): back at the 30-min price and leave a lay at HALF the odds;
      if it trades that low in running you're green (price/lay - 1 per point, whatever wins), if not the back bet
      just stands (win or lose)."""
    smap = _style_map(db, o, rows)
    if not smap:
        return ["  4. FRONT RUNNERS: no running styles (run factorindex first)"]
    sty = np.array([smap.get(int(i), "?") for i in rows])
    nF = np.zeros(len(rows), int)
    for a, n in zip(rs_start, rsz):
        nF[a:a + n] = int((sty[a:a + n] == "F").sum())
    ipmin = np.zeros(len(rows))
    bfin = {}
    for d, nm, ip in db.execute("SELECT date, name, ipmin FROM bfsp WHERE ipmin > 1"):
        bfin[(d, _norm(nm))] = ip
    for j, i in enumerate(rows):
        ipmin[j] = bfin.get((o["date"][i], o["name"][i]), 0.0)
    lay = 1 + (wp - 1) / 2

    def ta(m):
        tr = wp[m] / bs[m] - 1
        tr = np.where(tr > 0, tr * (1 - COMM), tr)
        ups = sum(1 for mm in set(mon[m]) if tr[mon[m] == mm].sum() > 0)
        return f"A {tr.mean():+.2%}/bet ({ups}/{len(set(mon[m]))} mths)"

    def tb(m):
        m = m & (ipmin > 1) & (yr >= 2023)
        if m.sum() < 30:
            return "B too few"
        hit = ipmin[m] <= lay[m]
        green = wp[m] / lay[m] - 1
        res = np.where(hit, green, np.where(y[m] > 0, wp[m] - 1, -1.0))
        res = np.where(res > 0, res * (1 - COMM), res)
        ups = sum(1 for mm in set(mon[m]) if res[mon[m] == mm].sum() > 0)
        return (f"B n{int(m.sum())} traded half-odds in running {hit.mean():.0%} · {res.mean():+.1%}/bet "
                f"({ups}/{len(set(mon[m]))} mths)")
    groups = [
        ("every runner", band),
        ("front runners (usually lead)", band & (sty == "F")),
        ("LONE front runner (only one)", band & (sty == "F") & (nF == 1)),
        ("front runner, 3lb+ well in", band & (sty == "F") & (rel >= 3)),
        ("front runner, 7lb+ well in", band & (sty == "F") & (rel >= 7)),
        ("LONE front runner, 3lb+ well in", band & (sty == "F") & (nF == 1) & (rel >= 3)),
        ("prominent, 3lb+ well in", band & (sty == "P") & (rel >= 3)),
        ("held up, 3lb+ well in", band & (sty == "H") & (rel >= 3)),
        ("held up, 7lb+ WRONG side", band & (sty == "H") & (rel <= -7)),
        ("front runner, 7lb+ WRONG side", band & (sty == "F") & (rel <= -7)),
    ]
    out = [f"  4. FRONT RUNNERS × FORM LINE (style known for {np.mean(sty != '?'):.0%} of runners) · TRADE A = back "
           "30-min, lay BSP (2016-26) · TRADE B = back 30-min, lay at half the odds in running (2023-26)"]
    for lab, m in groups:
        k = int(m.sum())
        if k < 30:
            out.append(f"    {lab:34} n{k} (too few)")
            continue
        out.append(f"    {lab:34} n{k:<5} won {y[m].mean():.0%} · {ta(m)} · {tb(m)}")
    return out
