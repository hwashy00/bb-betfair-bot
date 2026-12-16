"""Harry's first race type, done properly (16 Dec 2026): GB Class 4/5 HANDICAP HURDLES.

The market-error model: start from Betfair's price near the off (the closest thing to the true price) and learn ONLY
where it is wrong, from Harry's two angles - TRAINER INTENT and WELL HANDICAPPED. A factor the market already prices
gets ~x1.00 by itself. Bets at BSP (2% commission).

Walk-forward, like live: for each month from Jan 2025, train on every race BEFORE that month (from Jan 2023, when the
Betfair prices start), then 'bet' that month. 24 honest months, each judged on races the model had not seen.
"""
from __future__ import annotations

import logging
import math
import time

import numpy as np

from . import valuetest as vt
from .bftest import _collect_all, _norm

log = logging.getLogger(__name__)
COMM = 0.02
START = 20230101
TEST_FROM = 20250101
RIDGES = (20, 50, 100, 200, 500, 1000, 3000)
MIN_COUNTS = (60, 150, 300)
INTENT = ("STABLE JOCKEY", "CLAIMER", "jockey change", "travelled × yard runners", "headgear", "wind op run",
          "first run for new yard", "INTENT", "class vs last run", "yard form", "yard ran well 14d",
          "claimer × near winning mark", "days since run")
HANDICAPPED = ("mark vs last win", "below win mark, win age", "vs ceiling", "best RPR ever vs OR",
               "best RPR last 3 vs OR", "last RPR vs OR", "plateau", "SINCE LAST WIN", "handicap runs", "ex-Flat",
               "OTHER CODE", "won LTO, raised", "RPR trend")
FAMILIES = INTENT + HANDICAPPED


def fit_offset(X_rows, X_cols, n, T, y, off, race_start, ridge=20.0, iters=12):
    """Conditional logit with a fixed offset (log market chance): score = off + Xw."""
    w = np.zeros(T)
    bounds = list(race_start) + [n]
    order = np.argsort(X_rows, kind="stable")
    rows, cols = X_rows[order], X_cols[order]
    for _ in range(iters):
        p = vt._softmax_by_race(off + vt._scores(rows, cols, n, w), race_start)
        X = np.zeros((n, T), dtype=np.float64)
        X[rows, cols] = 1.0
        g = X.T @ (y - p) - ridge * w
        H = (X * p[:, None]).T @ X + ridge * np.eye(T)
        M = np.add.reduceat(X * p[:, None], np.array(bounds[:-1]))
        H -= M.T @ M
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-5:
            break
    return w


def run(hist, horse_names: dict, min_count: int = 60) -> str:
    from .bfsp import ensure as bf_ensure
    t0 = time.time()
    db = hist.db
    bf_ensure(db)
    bf = {(d, _norm(n)): (b, w) for d, n, b, w in db.execute(
        "SELECT date, name, bsp, ppwap FROM bfsp WHERE bsp > 1 AND ppwap > 1 AND date >= '2023-01-01'")}
    d = _collect_all(hist)
    flat, offs, _per, _price, won, race = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)
    n_all = len(won)
    hurdle_tok = {i for i, nm in enumerate(d.names) if nm.startswith("race type (all runners) = ") and
                  nm.endswith(" hurdle")}
    cls = np.array([str(c) for c in d.cband], dtype=object)
    target = np.zeros(n_all, bool)
    for i in np.flatnonzero(day >= START):
        if cls[i].startswith(("Class 4", "Class 5")) and "handicap" in cls[i] and "non-handicap" not in cls[i]:
            if any(int(t) in hurdle_tok for t in flat[offs[i]:offs[i + 1]]):
                target[i] = True
    bsp, wap = np.zeros(n_all), np.zeros(n_all)
    for i in np.flatnonzero(target):
        ds = str(day[i])
        hit = bf.get((f"{ds[:4]}-{ds[4:6]}-{ds[6:]}", horse_names.get(d.horse[i]) or _norm(d.key[i][2])))
        if hit:
            bsp[i], wap[i] = hit
    # whole races only: every runner priced, exactly one winner
    idx = np.flatnonzero(target)
    idx = idx[np.lexsort((idx, race[idx]))]
    r = race[idx]
    st = np.flatnonzero(np.r_[True, r[1:] != r[:-1]])
    sz = np.diff(np.append(st, len(idx)))
    keep_races = [k for k in range(len(st)) if (wap[idx[st[k]:st[k] + sz[k]]] > 1).all()
                  and won[idx[st[k]:st[k] + sz[k]]].sum() == 1 and sz[k] >= 4]
    rows = np.concatenate([idx[st[k]:st[k] + sz[k]] for k in keep_races])
    r = race[rows]
    rs = np.flatnonzero(np.r_[True, r[1:] != r[:-1]])
    rsz = np.diff(np.append(rs, len(rows)))
    q = 1 / wap[rows]
    q = q / np.repeat(np.add.reduceat(q, rs), rsz)  # market chance, margin removed race by race
    off = np.log(np.clip(q, 1e-6, 1))
    y = won[rows].astype(float)
    rday = day[rows]
    # Harry's factor families only, frequent enough in 2023-24
    fam = np.array([any(d.names[i].startswith(f) for f in FAMILIES) for i in range(len(d.names))])
    run_of_all = np.repeat(np.arange(n_all), np.diff(offs))
    sel_runs = np.zeros(n_all, bool)
    sel_runs[rows[rday < TEST_FROM]] = True
    cnt = np.bincount(flat[sel_runs[run_of_all]], minlength=len(d.names))
    keep = np.flatnonzero(fam & (cnt >= min_count))
    kc = np.full(len(d.names), -1)
    kc[keep] = np.arange(len(keep))
    Xr, Xc = vt._design(d, rows, kc, flat, offs)
    T = len(keep)
    out = [f"CLASS 4/5 HANDICAP HURDLES (GB) - market-error model · {len(rs):,} whole races, {len(rows):,} runners "
           f"with Betfair prices 2023-26 · {T} factors from your two angles (trainer intent, well handicapped)"]
    race_of_row = np.repeat(np.arange(len(rs)), rsz)

    def sub(races, XR, XC):
        m = np.isin(race_of_row, races)
        ii = np.flatnonzero(m)
        remap = np.full(len(rows), -1)
        remap[ii] = np.arange(len(ii))
        mm = m[XR]
        starts = np.flatnonzero(np.r_[True, race_of_row[ii][1:] != race_of_row[ii][:-1]])
        return ii, remap[XR[mm]], XC[mm], starts

    def cols(mc):
        kcols = np.flatnonzero(cnt[keep] >= mc)
        cmap = np.full(T, -1)
        cmap[kcols] = np.arange(len(kcols))
        mk = cmap[Xc] >= 0
        return kcols, Xr[mk], cmap[Xc[mk]]
    # choose shrink + factor count on 2023 -> 2024 only, then lock (2025-26 never looked at)
    tr0 = np.flatnonzero(rday[rs] < 20240101)
    va0 = np.flatnonzero((rday[rs] >= 20240101) & (rday[rs] < TEST_FROM))
    best = None
    grid = []
    for mc in (min_count, min_count * 5 // 2, min_count * 5):
        kcols, XR, XC = cols(mc)
        if not len(kcols):
            continue
        ii, rr, cc, sts = sub(tr0, XR, XC)
        jj, rr2, cc2, sts2 = sub(va0, XR, XC)
        for rg in RIDGES:
            w = fit_offset(rr, cc, len(ii), len(kcols), y[ii], off[ii], sts, ridge=rg)
            ll = vt._ll(vt._softmax_by_race(off[jj] + vt._scores(rr2, cc2, len(jj), w), sts2), y[jj])
            grid.append((mc, rg, len(kcols), ll))
            if best is None or ll < best[3]:
                best = (mc, rg, len(kcols), ll)
    mkt24 = vt._ll(q[np.isin(race_of_row, va0)], y[np.isin(race_of_row, va0)])
    out.append(f"  TUNING (train 2023, check 2024, {len(va0):,} races) · Betfair near-off alone {mkt24:.5f}:")
    for mc in (min_count, min_count * 5 // 2, min_count * 5):
        row = [g for g in grid if g[0] == mc]
        if row:
            out.append(f"    factors seen {mc}+ times ({row[0][2]}): " +
                       " · ".join(f"shrink {g[1]:g} {g[3]:.5f}" for g in row))
    mc_b, rg_b, T_b, ll_b = best
    out.append(f"  LOCKED: factors seen {mc_b}+ times ({T_b}), shrink {rg_b:g} · 2024 {ll_b:.5f} vs Betfair {mkt24:.5f} "
               f"({'BEATS' if ll_b < mkt24 else 'does NOT beat'} Betfair)")
    kcols, XRb, XCb = cols(mc_b)
    keep = keep[kcols]
    T = len(kcols)
    Xr, Xc = XRb, XCb
    # walk-forward by month with the locked setting
    months = sorted({int(x) // 100 for x in rday if x >= TEST_FROM})
    p_wf = np.full(len(rows), np.nan)
    for mth in months:
        tr_r = np.flatnonzero(rday[rs] < mth * 100 + 1)
        te_r = np.flatnonzero(rday[rs] // 100 == mth)
        if len(tr_r) < 300 or not len(te_r):
            continue
        ii, rr, cc, sts = sub(tr_r, Xr, Xc)
        w = fit_offset(rr, cc, len(ii), T, y[ii], off[ii], sts, ridge=rg_b)
        jj, rr2, cc2, sts2 = sub(te_r, Xr, Xc)
        p_wf[jj] = vt._softmax_by_race(off[jj] + vt._scores(rr2, cc2, len(jj), w), sts2)
    test = ~np.isnan(p_wf)
    yt = y[test]
    out.append(f"  walk-forward {months[0] // 100}-{months[0] % 100:02d} to {months[-1] // 100}-{months[-1] % 100:02d}: "
               f"{int(test.sum()):,} runners · accuracy (lower = better): Betfair near-off {vt._ll(q[test], yt):.5f} · "
               f"BSP {vt._ll(np.clip(1 / bsp[rows][test], 1e-6, .99), yt):.5f} · OURS {vt._ll(p_wf[test], yt):.5f}")
    # final weights (everything to date) - what the model thinks the market gets wrong
    all_st = np.flatnonzero(np.r_[True, race_of_row[1:] != race_of_row[:-1]])
    w_all = fit_offset(Xr, Xc, len(rows), T, y, off, all_st, ridge=rg_b)
    cnt_k = np.bincount(Xc, minlength=T)
    out.append("  what the market gets wrong, per your factors (×chance on top of Betfair's price; ~1.00 = priced right):")
    for j in sorted(range(T), key=lambda j: -abs(w_all[j]))[:20]:
        tag = "intent" if any(d.names[int(keep[j])].startswith(f) for f in INTENT) else "handicap"
        out.append(f"    ×{math.exp(w_all[j]):.2f}  [{tag:8}] {d.names[int(keep[j])][:70]}  (n{cnt_k[j]})")
    b = bsp[rows]
    yr = rday // 10000
    mon = rday // 100

    def line(m, lab):
        k = int(m.sum())
        if k < 30:
            return f"    {lab:28} n{k} (too few)"
        pl = np.where(y[m] > 0, (b[m] - 1) * (1 - COMM), -1.0)
        ys = " | ".join(f"{yy} n{int((m & (yr == yy)).sum())} {np.where(y[m & (yr == yy)] > 0, (b[m & (yr == yy)] - 1) * (1 - COMM), -1.0).mean():+.0%}"
                        for yy in (2025, 2026) if (m & (yr == yy)).sum() >= 15)
        mons = [np.where(y[m & (mon == mm)] > 0, (b[m & (mon == mm)] - 1) * (1 - COMM), -1.0).sum()
                for mm in months if (m & (mon == mm)).any()]
        up = sum(1 for x in mons if x > 0)
        return (f"    {lab:28} n{k:<5} won {int(y[m].sum()):<4} ROI at BSP {pl.mean():+.1%} ({pl.sum():+.0f}pt) · "
                f"{ys} · winning months {up}/{len(mons)}")
    wp = wap[rows]
    # pick using only what's known BEFORE the off (near-off price), settle at BSP
    band = test & (wp >= 4) & (wp <= 21)
    out.append("  BETS 2025-26 walk-forward · picked vs the near-off price (3/1-20/1), settled at BSP:")
    out.append(line(band, "every runner (baseline)"))
    for g in (1.03, 1.05, 1.10, 1.20):
        out.append(line(band & (p_wf * wp >= g), f"ours {g - 1:.0%}+ better than near-off"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)
