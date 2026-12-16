"""The clean Betfair backtest (Harry, 16 Dec 2026). Each METHOD tested on its own, on EVERY GB/IRE handicap runner
2024-2026 (not a 1-in-15 sample), at the prices Harry actually bets: Betfair.

- Form model retrained on races BEFORE 2023 only. 2023 = calibration year (the price blend is fitted there).
  2024, 2025, 2026 = three unseen years, each reported separately.
- Prices: Betfair's free daily files - pre-off weighted average price (≈ the last minutes before the off, Harry's
  '10 minutes before'), the morning average (before 11am) and BSP. 2% commission on winnings.

Methods (each separate, nothing tuned on 2024-26):
  M1  MODEL VALUE: back when our price is X% shorter than the pre-off Betfair price.
  M2  M1 + Harry's skip rules (trip change, comeback flop, fit flop, never travelled, inexperienced claimer).
  M3  Harry's skip rules ALONE: every handicap runner with the flag - does it lose more than its price says?
  M4  M1 taken at the MORNING Betfair price (only runners with £50+ traded before 11am).
"""
from __future__ import annotations

import logging
import math
import re
import time

import numpy as np

from . import valuetest as vt

log = logging.getLogger(__name__)
TRAIN_END = 20230101
CAL_END = 20240101
COMM = 0.02


def _norm(x) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", str(x or "").lower()))


def _collect_all(hist) -> "vt.RunData":
    """EVERY GB/IRE jumps run 2016-2026 with an SP (the usual backtest only keeps 2024+ runs that the results feed
    gave a BSP - most recent ones have none, which is why its exams were small)."""
    from .factors import target_rows
    d = vt.RunData()
    for f, price, won, day, c, rid, r in target_rows(hist, with_row=True, era=("2016-01-01", "2026-12-31")):
        ctx = vt._ctx(r, price, c)
        f = dict(f)
        f.update(ctx)
        d.add_run(f, price, won, day, rid, r["horse_id"], r.get("sp"), r.get("pos"), r.get("field"), r.get("hcap"))
        d.key.append((day, r.get("course") or "", r.get("horse") or ""))
        d.cband.append(ctx["race: class"])
    return d


def run(hist, horse_names: dict, min_count: int = 200) -> str:
    from .bfsp import ensure as bf_ensure
    from .values import flags as harry_flags
    t0 = time.time()
    db = hist.db
    bf_ensure(db)
    bf = {(d, _norm(n)): (b, w, m, mv) for d, n, b, w, m, mv in db.execute(
        "SELECT date, name, bsp, ppwap, morningwap, mvol FROM bfsp WHERE bsp > 1")}
    d = _collect_all(hist)
    flat, offs, _per, _price, won, race = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)
    n = len(won)
    hcap = np.frombuffer(d.hcap, dtype=np.int8).astype(bool)
    # Betfair prices for every runner 2023+
    bsp, wap, mwap, mvol = (np.zeros(n) for _ in range(4))
    for i in np.flatnonzero(day >= TRAIN_END):
        ds = str(day[i])
        nm = horse_names.get(d.horse[i]) or _norm(d.key[i][2])
        hit = bf.get((f"{ds[:4]}-{ds[4:6]}-{ds[6:]}", nm))
        if hit:
            bsp[i], wap[i], mwap[i], mvol[i] = (x or 0 for x in hit)
    # ---- form model on races before 2023 only ----
    order = np.lexsort((np.arange(n), race))
    ro = race[order]
    starts = np.flatnonzero(np.r_[True, ro[1:] != ro[:-1]])
    sizes = np.diff(np.append(starts, n))
    one_winner = np.add.reduceat(won[order], starts) == 1
    race_day = day[order][starts]

    def runners(mask_race):
        sel = np.flatnonzero(mask_race)
        idx = np.concatenate([order[starts[k]:starts[k] + sizes[k]] for k in sel]) if len(sel) else np.array([], int)
        st = np.r_[0, np.cumsum(sizes[sel])[:-1]] if len(sel) else np.array([], int)
        return idx, st
    tr, tr_st = runners(one_winner & (race_day < TRAIN_END))
    run_of = np.repeat(np.arange(n), np.diff(offs))
    in_tr = np.zeros(n, bool)
    in_tr[tr] = True
    cnt = np.bincount(flat[in_tr[run_of]], minlength=len(d.names))
    keep = np.array([i for i in np.flatnonzero(cnt >= min_count) if not d.names[i].startswith("price =")], dtype=int)
    kc = np.full(len(d.names), -1)
    kc[keep] = np.arange(len(keep))
    rows, cols = vt._design(d, tr, kc, flat, offs)
    w = vt.fit_form(rows, cols, len(tr), len(keep), won[tr], tr_st)
    te, te_st = runners(race_day >= TRAIN_END)
    r2, c2 = vt._design(d, te, kc, flat, offs)
    p_form = np.zeros(n)
    p_form[te] = vt._softmax_by_race(vt._scores(r2, c2, len(te), w), te_st)
    log.info("bftest: form model on %d runs, %d factors (%.0fs)", len(tr), len(keep), time.time() - t0)
    # ---- blend with the pre-off Betfair price, fitted on 2023 only ----
    has = (day >= TRAIN_END) & (bsp > 1) & (wap > 1) & hcap
    cal, test = has & (day < CAL_END), has & (day >= CAL_END)

    def X(m):
        return np.column_stack([vt._logit(np.clip(1 / wap[m], 1e-4, 0.98)), vt._logit(np.clip(p_form[m], 1e-4, 0.98))])
    wb = vt._logistic(X(cal), won[cal].astype(float))
    p = np.zeros(n)
    p[test] = vt._pred(wb, X(test))
    yt = won[test].astype(float)
    out = [f"CLEAN BETFAIR BACKTEST - every GB/IRE handicap runner with Betfair prices · form model trained on "
           f"{len(tr):,} runs before 2023 ({len(keep)} factors) · blend fitted on 2023 ({int(cal.sum()):,} runners) · "
           f"tested on 2024-26 ({int(test.sum()):,} runners, none seen before)",
           f"  accuracy 2024-26 (lower = better): pre-off Betfair price alone {vt._ll(np.clip(1 / wap[test], 1e-4, .98), yt):.4f}"
           f" · BSP {vt._ll(np.clip(1 / bsp[test], 1e-4, .98), yt):.4f} · OURS (form + pre-off) {vt._ll(p[test], yt):.4f}"
           f" · weight on our form {wb[2]:+.2f} (0 = adds nothing)", ""]
    # Harry's flags for every test runner
    names = d.names
    fl = np.array([""] * n, dtype=object)
    for i in np.flatnonzero(test):
        toks = {names[t] for t in flat[offs[i]:offs[i + 1]]}
        fl[i] = "|".join(harry_flags({"toks": toks}))
    skip_words = ("big trip change", "flopped on comeback", "flopped when fit", "never travelled", "inexperienced claimer")
    skipped = np.array([any(s in str(x) for s in skip_words) for x in fl])
    yr = day // 10000

    def roi(m, price):
        k = int(m.sum())
        if k == 0:
            return k, 0, float("nan")
        r = np.where(won[m] > 0, (price[m] - 1) * (1 - COMM), -1.0)
        return k, int(won[m].sum()), r.mean()

    def line(m, price, lab):
        k, wn, r = roi(m, price)
        if k < 30:
            return f"    {lab:34} n{k} (too few)"
        rb = roi(m, bsp)[2]
        years = " | ".join(f"{y} n{roi(m & (yr == y), price)[0]} {roi(m & (yr == y), price)[2]:+.0%}"
                           for y in (2024, 2025, 2026) if roi(m & (yr == y), price)[0] >= 15)
        return f"    {lab:34} n{k:<5} won {wn:<4} ROI {r:+.1%} · at BSP {rb:+.1%} · {years}"
    band = test & (wap >= 5) & (wap <= 21)
    out.append("BASELINE - every handicap runner 4/1-20/1, no model:")
    out.append(line(band, wap, "back them all at the pre-off price"))
    out.append("")
    out.append("M1 MODEL VALUE - our price X% shorter than the pre-off Betfair price (4/1-20/1), back at that price:")
    for g in (1.05, 1.10, 1.20, 1.30):
        out.append(line(band & (p * wap >= g), wap, f"{g - 1:.0%}+ value"))
    out.append("")
    out.append("M2 = M1 + Harry's skip rules (trip change, comeback flop, fit flop, never travelled, claimer):")
    for g in (1.05, 1.10, 1.20, 1.30):
        out.append(line(band & (p * wap >= g) & ~skipped, wap, f"{g - 1:.0%}+ value, skips applied"))
    out.append("")
    out.append("M3 Harry's skip rules ALONE - every handicap runner with the flag, backed at the pre-off price "
               "(a good 'avoid' rule loses MORE than the baseline):")
    for s in skip_words:
        m = test & np.array([s in str(x) for x in fl])
        out.append(line(m, wap, s))
    out.append(line(test & ~skipped, wap, "no flag at all (for comparison)"))
    out.append("")
    mm = band & (mwap > 1) & (mvol >= 50)
    out.append("M4 = M1 at the MORNING Betfair price (£50+ traded before 11am):")
    out.append(line(mm, mwap, "baseline: every runner, morning price"))
    for g in (1.10, 1.20):
        out.append(line(mm & (p * wap >= g), mwap, f"{g - 1:.0%}+ value, morning price"))
    out.append(f"\n({time.time() - t0:.0f}s)")
    return "\n".join(out)
