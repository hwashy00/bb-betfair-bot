"""Our own odds vs the bookies - built and judged on races the model has never seen.

1. FORM ODDS: odds from form alone, no prices at all. A conditional logit (every race's chances add up to 100%)
   on every factor value the miner uses, fitted on 2016 - Feb 2025.
2. OUR ODDS: the form odds blended with the bookie's first-show price (the Benter approach used by the big
   racing syndicates: the market knows a lot, the model adds what it misses). Blend fitted on Mar-Dec 2025.
3. EXAM, Jan 2026 on: are our odds more accurate than the bookie's and than BSP? And the ROI from backing
   every horse whose first-show bookie price is X% bigger than our price.

Bookie price history only exists for core-angle horses plus a random 1-in-15 sample of other runners, so the
exam is reported on the random sample (fair) and on everything with prices (more bets, not random).
"""
from __future__ import annotations

import json
import math
import os
import time
import zlib
from array import array

import numpy as np

from .miner import Data, _ctx

FIT_END = "2025-03-01"  # form model: races before this
BLEND_END = "2026-01-01"  # blend: Mar-Dec 2025 · exam: from this date
MARKET_KEYS = ("price", "BSP")
BANDS_ALL = range(6)  # factors that use today's price are left out: form odds must not peek


def _market(key: str) -> bool:
    return any(m in key for m in MARKET_KEYS)


class RunData(Data):
    """Miner data plus who / when / SP, so runners can be matched to bookie prices."""

    def __init__(self):
        super().__init__()
        self.horse: list[str] = []
        self.rid: list[str] = []
        self.day = array("I")
        self.sp = array("d")
        self.pos = array("H")
        self.field = array("H")
        self.hcap = array("b")
        self.key: list[tuple] = []  # (day, course, horse) to find the Betfair history row
        self.cband: list[str] = []  # e.g. "Class 3 handicap", "Ireland non-handicap"

    def add_run(self, tokens, price, won, day, race_id, horse_id, sp, pos=None, field=0, hcap=0):
        self.add({k: v for k, v in tokens.items() if not _market(k)}, price, won, day, race_id)
        self.horse.append(horse_id)
        self.rid.append(race_id)
        self.day.append(int(day.replace("-", "")))
        self.sp.append(sp or 0.0)
        self.pos.append(int(pos) if pos else (1 if won else 99))
        self.field.append(int(field or 0))
        self.hcap.append(1 if hcap else 0)


LOW_GRADE = ("Class 4", "Class 5-7")  # GB lower grades (handicaps and non-handicaps)
HIGH_GRADE = ("Class 1-2", "Class 3")  # GB top end: Graded / Listed / better handicaps


def collect(hist, codes: str = "HCB", low: bool = False, high: bool = False) -> RunData:
    """low / high: only GB Class 4-7 / Class 1-3 races, so the model learns that level of racing on its own."""
    from .factors import target_rows

    d = RunData()
    for f, price, won, day, c, rid, r in target_rows(hist, with_row=True, era=("2016-01-01", "2023-12-31"),
                                                     bsp_from="2024-01-01", codes=codes):
        ctx = _ctx(r, price, c)
        if low and not str(ctx["race: class"]).startswith(LOW_GRADE):
            continue
        if high and not str(ctx["race: class"]).startswith(HIGH_GRADE):
            continue
        f = dict(f)
        f.update(ctx)
        d.add_run(f, price, won, day, rid, r["horse_id"], r.get("sp"), r.get("pos"), r.get("field"), r.get("hcap"))
        d.key.append((day, r.get("course") or "", r.get("horse") or ""))
        d.cband.append(_ctx(r, price, c)["race: class"])
    return d


def _design(d: RunData, idx: np.ndarray, keep_cols: np.ndarray, flat, offs):
    """Rows `idx` (already in race order) -> (row index, column) pairs for the kept tokens."""
    starts, ends = offs[idx], offs[idx + 1]
    lens = ends - starts
    rows = np.repeat(np.arange(len(idx)), lens)
    cum = np.cumsum(lens)
    pos = np.arange(int(cum[-1]) if len(cum) else 0) + np.repeat(starts - (cum - lens), lens)
    toks = flat[pos]
    col = keep_cols[toks]
    m = col >= 0
    return rows[m], col[m]


def _scores(rows, cols, n, w):
    return np.bincount(rows, weights=w[cols], minlength=n)


def _softmax_by_race(s, race_start):
    mx = np.maximum.reduceat(s, race_start)
    sizes = np.diff(np.append(race_start, len(s)))
    e = np.exp(s - np.repeat(mx, sizes))
    tot = np.add.reduceat(e, race_start)
    return e / np.repeat(tot, sizes)


def fit_form(rows, cols, n, T, y, race_start, ridge=40.0, iters=10, chunk=40000):
    """Conditional logit by Newton steps. Hessian = X'diag(p)X - sum over races of (X_r'p_r)(X_r'p_r)'."""
    w = np.zeros(T)
    order = np.argsort(rows, kind="stable")
    rows, cols = rows[order], cols[order]
    bounds = list(race_start) + [n]
    for _ in range(iters):
        p = _softmax_by_race(_scores(rows, cols, n, w), race_start)
        g = -ridge * w
        H = np.eye(T) * ridge
        # chunks on race boundaries
        ci = 0
        while ci < len(race_start):
            cj = min(len(race_start), ci + max(1, chunk // 10))
            s, e = bounds[ci], bounds[cj]
            lo, hi = np.searchsorted(rows, s), np.searchsorted(rows, e)
            X = np.zeros((e - s, T), dtype=np.float32)
            X[rows[lo:hi] - s, cols[lo:hi]] = 1.0
            pc = p[s:e]
            g += X.T @ (y[s:e] - pc)
            H += ((X * pc[:, None].astype(np.float32)).T @ X).astype(np.float64)
            M = np.add.reduceat(X * pc[:, None].astype(np.float32), np.array(bounds[ci:cj]) - s)
            H -= (M.T @ M).astype(np.float64)
            ci = cj
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-4:
            break
    return w


def ew_terms(field, hcap):
    """Standard UK each-way terms -> (places paid, fraction of the odds). ≤4 runners: win only."""
    field, hcap = np.asarray(field), np.asarray(hcap)
    places = np.where(field <= 4, 1, np.where(field <= 7, 2, np.where(hcap.astype(bool) & (field >= 16), 4, 3)))
    frac = np.where(field <= 4, 1.0, np.where((field <= 7) | (hcap.astype(bool) & (field >= 12)), 0.25, 0.2))
    return places, frac


def _logit(p):
    p = np.clip(p, 1e-4, 0.98)
    return np.log(p / (1 - p))


def _logistic(X, y, iters=30):
    X = np.column_stack([np.ones(len(y)), X])
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (y - p)
        H = (X * (p * (1 - p))[:, None]).T @ X + np.eye(X.shape[1]) * 1e-6
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-8:
            break
    return w


def _pred(w, X):
    X = np.column_stack([np.ones(len(X)), X])
    return 1 / (1 + np.exp(-X @ w))


def _ll(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


WHEN = {"first": "first show", "1730": "17:30 night-before", "10am": "10am", "60": "60 min before"}


def bookie_prices(hist, when: str = "first") -> dict:
    """(race_id, horse_id) -> (best bookie price at `when`, group, median bookie price) from the odds history.
    when: 'first' = first show, '1730' = 17:30 UK the evening before (when the live list is made),
    '10am' = 10:00 UK on race day, '60' = an hour before the off."""
    from datetime import datetime, timedelta

    from .oddshist import UK, _ensure, first_show, first_show_median, price_at

    import sqlite3
    try:
        _ensure(hist.db)
    except sqlite3.OperationalError:  # another job holds the write lock - the tables exist already, we only read
        pass
    offs = {}
    if when != "first":
        for rid, off in hist.db.execute("SELECT race_id, off FROM races2 WHERE date >= '2025-03-01'"):
            try:
                offs[rid] = datetime.fromisoformat(off)
            except (TypeError, ValueError):
                pass
    out = {}
    for rid, hid, grp, raw in hist.db.execute("SELECT race_id, horse_id, grp, raw FROM odds_raw"):
        try:
            odds = json.loads(zlib.decompress(raw))
            med = None
            if when == "first":
                p = first_show(odds)[0]
                med = first_show_median(odds)
            else:
                off = offs.get(rid)
                if not off:
                    continue
                if when == "10am":
                    loc = off.astimezone(UK)
                    at = datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK)
                elif when == "1730":  # when the live list is made: 17:30 UK the evening before - prices you can get
                    loc = (off.astimezone(UK) - timedelta(days=1))
                    at = datetime(loc.year, loc.month, loc.day, 17, 30, tzinfo=UK)
                else:
                    at = off - timedelta(minutes=60)
                p = price_at(odds, at)
        except Exception:  # noqa: BLE001
            continue
        if p and p > 1:
            out[(rid, hid)] = (p, grp, med if med and med > 1 else p)
    return out


def run(hist, min_count: int = 200, when: str = "first", codes: str = "HCB", low: bool = False,
        high: bool = False) -> str:
    t0 = time.time()
    if low or high:
        d = collect(hist, codes, low=low, high=high)
        min_count = min(min_count, 100)  # fewer races at one level: let rarer factors in
    else:
        d = collect(hist) if codes == "HCB" else collect(hist, codes)
    flat, offs, _per, price, won, race = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)
    sp = np.frombuffer(d.sp, dtype=np.float64)
    n_all = len(price)
    fit_end, blend_end = int(FIT_END.replace("-", "")), int(BLEND_END.replace("-", ""))
    # every runner in race order (races are kept whole: all of a race's runners share a day)
    order = np.lexsort((np.arange(n_all), race))
    race_o = race[order]
    starts = np.flatnonzero(np.r_[True, race_o[1:] != race_o[:-1]])
    # races with exactly one winner among the runners we have
    wins_per = np.add.reduceat(won[order], starts)
    good_race = wins_per == 1
    # tokens: frequent enough in the training window, never price-based
    train_mask_run = day < fit_end
    run_of = np.repeat(np.arange(n_all), np.diff(offs))
    cnt = np.bincount(flat[train_mask_run[run_of]], minlength=len(d.names))
    keep = np.where(cnt >= min_count)[0]
    keep = np.array([i for i in keep if not d.names[i].startswith("price =")], dtype=int)
    keep_cols = np.full(len(d.names), -1)
    keep_cols[keep] = np.arange(len(keep))
    T = len(keep)

    def subset(mask_race):
        """Runner indices (race order) of the races selected, plus their race starts."""
        sel_r = np.where(mask_race)[0]
        sizes = np.diff(np.append(starts, n_all))
        idx = np.concatenate([order[starts[r]:starts[r] + sizes[r]] for r in sel_r]) if len(sel_r) else np.array([], int)
        rs = np.cumsum(np.r_[0, sizes[sel_r][:-1]]) if len(sel_r) else np.array([], int)
        return idx, rs
    race_day = day[order[starts]]
    tr_idx, tr_rs = subset(good_race & (race_day < fit_end))
    rows, cols = _design(d, tr_idx, keep_cols, flat, offs)
    w = fit_form(rows, cols, len(tr_idx), T, won[tr_idx], tr_rs)
    t_fit = time.time()
    # form odds for every later race (all runners, so each race sums to 100%)
    te_idx, te_rs = subset(race_day >= fit_end)
    r2, c2 = _design(d, te_idx, keep_cols, flat, offs)
    p_form = np.zeros(n_all)
    if len(te_idx):
        p_form[te_idx] = _softmax_by_race(_scores(r2, c2, len(te_idx), w), te_rs)
    # match to bookie first-show prices
    bk = bookie_prices(hist, when)
    rows_m = []
    for i in te_idx:
        hit = bk.get((d.rid[i], d.horse[i]))
        if hit and price[i] > 1:
            rows_m.append((i, hit[0], hit[1] in ("sample", "flat"), hit[2] if len(hit) > 2 else hit[0]))
    if not rows_m:
        return f"Form model fitted ({T} factors) but no bookie price history to test against - run oddsdl."
    ii = np.array([r[0] for r in rows_m])
    fs = np.array([r[1] for r in rows_m])
    samp = np.array([r[2] for r in rows_m])
    fs_med = np.array([r[3] for r in rows_m])
    y = won[ii]
    blend = day[ii] < blend_end
    exam = ~blend
    Xm = _logit(1 / fs)[:, None]
    Xb = np.column_stack([_logit(1 / fs), _logit(p_form[ii])])
    out = [f"{'FLAT / AW · ' if codes == 'F' else ''}{'LOWER-GRADE MODEL (GB Class 4-7 only) · ' if low else ''}{'TOP-GRADE MODEL (GB Class 1-3 only) · ' if high else ''}OUR ODDS vs THE BOOKIES at {WHEN[when].upper()} PRICES · form model on {len(tr_idx):,} runs (2016 - {FIT_END[:7]}), {T} factors, no prices",
           f"Blend fitted on {int(blend.sum()):,} priced runs (Mar-Dec 2025) · exam on {int(exam.sum()):,} runs from "
           f"{BLEND_END[:7]} the models never saw ({int((exam & samp).sum()):,} in the random sample)", ""]
    if blend.sum() < 200 or exam.sum() < 200:
        out.append("Not enough priced runs yet for a fair exam.")
        return "\n".join(out)
    wm = _logistic(Xm[blend], y[blend])
    wb = _logistic(Xb[blend], y[blend])
    pm, pb = _pred(wm, Xm), _pred(wb, Xb)
    pbsp = np.clip(1 / price[ii], 1e-4, 0.98)
    out.append("ACCURACY on the exam (log-loss, lower = better; the gap to BSP is what matters)")
    for lab, mask in (("random sample", exam & samp), ("all priced", exam)):
        if mask.sum() < 100:
            continue
        b = _ll(pbsp[mask], y[mask])
        res = [("BSP (sharpest)", b), (f"bookie {WHEN[when]}", _ll(pm[mask], y[mask])),
               ("form odds only", _ll(np.clip(p_form[ii][mask], 1e-4, .98), y[mask])), ("OUR ODDS (blend)", _ll(pb[mask], y[mask]))]
        out.append(f"  {lab} (n{int(mask.sum())}): " + " · ".join(f"{k} {v:.4f}" for k, v in res))
    out += _harry_section(d, flat, offs, ii, y, price[ii], fs, pb, exam, samp)
    out += _novice_chase_section(d, flat, offs, p_form, sp, price, won, race, day, fit_end, blend_end)
    if os.environ.get("SHARPEN") or SHARPEN:
        out += _sharpen_section(d, ii, y, fs, fs_med, p_form[ii], price[ii], blend, exam, samp,
                                (rows, cols, tr_idx, r2, c2, te_idx, te_rs, T, won, n_all))
    beat = _ll(pb[exam], y[exam]) < _ll(pm[exam], y[exam])
    out.append(f"  → our odds are {'MORE' if beat else 'NOT more'} accurate than the bookie's {WHEN[when]} price"
               f" · blend weight on form odds {wb[2]:.2f} (0 = adds nothing)")
    out += ["", f"VALUE BETS on the exam: back when the {WHEN[when]} bookie price is X% bigger than our price",
            "(ROI per £1 at that price, prices >50 ignored; BOG = paid the bigger of that price and SP)"]
    bsp_ii, sp_ii = price[ii], sp[ii]
    bands = np.searchsorted(np.array([3.0, 5.0, 10.0, 20.0, 50.0]), bsp_ii, side="right")

    def line(pick, mask):
        """ROI at first show / BOG, A/E vs BSP, and A/E vs horses at the SAME BSP (kills the fav-longshot effect)."""
        ret = np.where(y[pick] > 0, fs[pick] - 1, -1.0)
        bog = np.where(y[pick] > 0, np.maximum(fs[pick], sp_ii[pick]) - 1, -1.0)
        e = 1 / bsp_ii
        rate = np.ones(len(BANDS_ALL))
        for b in range(len(BANDS_ALL)):
            m = mask & (bands == b)
            if m.sum() and e[m].sum():
                rate[b] = y[m].sum() / e[m].sum()
        adj = (e[pick] * rate[bands[pick]]).sum()
        return (f"n{int(pick.sum()):<5} won {int(y[pick].sum()):<4} ROI {ret.mean():+.1%} · BOG {bog.mean():+.1%}"
                f" · A/E vs BSP {y[pick].sum() / max(e[pick].sum(), 1e-9):.2f} · vs same price {y[pick].sum() / max(adj, 1e-9):.2f}")
    out.append("BASELINE - back every runner at that price (what 'free' early-price value looks like):")
    for slab, mask in (("random", exam & samp), ("all", exam)):
        out.append(f"  {slab:6} " + line(mask & (fs <= 50), mask))
    for lab, p_ours in (("OUR ODDS (blend)", pb), ("form odds only", p_form[ii])):
        out.append(lab)
        for gap in (0.0, 0.05, 0.10, 0.20, 0.30):
            for slab, mask in (("random", exam & samp), ("all", exam)):
                pick = mask & (p_ours * fs >= 1 + gap) & (fs <= 50)
                if int(pick.sum()) < 20:
                    continue
                out.append(f"  gap ≥{gap:.0%} {slab:6} " + line(pick, mask))
    out += ["", f"OUR ODDS gap ≥10% (random sample) by {WHEN[when]} price:"]
    for lo, hi in ((1, 3), (3, 5), (5, 10), (10, 20), (20, 50)):
        pick = exam & samp & (pb * fs >= 1.10) & (fs > lo) & (fs <= hi)
        if pick.sum() >= 10:
            out.append(f"  {lo}-{hi:<3} " + line(pick, exam & samp))
    if d.cband:
        cb = np.array(d.cband, dtype=object)[ii]
        out += ["", f"OUR ODDS gap ≥10%, 4/1-19/1, by class (all priced - core horses included, so not random):"]
        for lab in sorted(set(cb)):
            pick = exam & (cb == lab) & (pb * fs >= 1.10) & (fs >= 5) & (fs <= 20)
            base = exam & (cb == lab) & (fs >= 5) & (fs <= 20)
            if pick.sum() >= 15:
                rb = np.where(y[base] > 0, fs[base] - 1, -1.0).mean()
                out.append(f"  {lab:26} " + line(pick, exam) + f" · (every runner there {rb:+.1%})")
    if d.cband:
        hc = np.array(["handicap" in c and "non-handicap" not in c for c in d.cband])[ii]
        live = exam & hc & (fs >= 5) & (fs <= 20)
        out += ["", "THE LIVE RULE (handicaps, 4/1-19/1) by size of edge - does backing only the strongest pay more?"]
        for lo, hi in ((0.10, 0.20), (0.20, 0.30), (0.30, 9.0), (0.10, 9.0), (0.25, 9.0)):
            for slab, mask in (("random", live & samp), ("all", live)):
                edge = pb * fs - 1
                pick = mask & (edge >= lo) & (edge < hi)
                if pick.sum() >= 15:
                    lab = f"{lo:.0%}+" if hi > 5 else f"{lo:.0%}-{hi:.0%}"
                    out.append(f"  edge {lab:8} {slab:6} " + line(pick, exam))
    out += _moves_section(hist, d, ii, fs, y, exam, samp, pb, line)
    out += _full_rule_by_period(getattr(hist, "db", None), d, ii, y, fs, pb, samp) if hist is not None else []
    out += _sp_vs_bsp(fs, sp_ii, bsp_ii, y, exam, pb, np.array(d.cband, dtype=object)[ii] if d.cband else None)
    out += _lay_section(fs, bsp_ii, y, exam, samp, pb, line, np.array(d.cband, dtype=object)[ii] if d.cband else None,
                        p_form[ii])
    out += ["", "EACH-WAY on the exam (standard terms: 5-7 runners 2 places ¼ · 8+ 3 places ⅕ · handicaps 12-15 "
            "3 places ¼, 16+ 4 places ¼; ≤4 runners win only). ROI on the whole EW stake, BOG on both parts:"]
    pos_ii = np.frombuffer(d.pos, dtype=np.uint16)[ii].astype(int)
    fld_ii = np.frombuffer(d.field, dtype=np.uint16)[ii].astype(int)
    hc_ii = np.frombuffer(d.hcap, dtype=np.int8)[ii].astype(int)
    places, frac = ew_terms(fld_ii, hc_ii)

    def ew_line(pick):
        px = np.maximum(fs[pick], np.where(sp_ii[pick] > 1, sp_ii[pick], 0))
        win = np.where(y[pick] > 0, px - 1, -1.0)
        plc = np.where(pos_ii[pick] <= places[pick], (px - 1) * frac[pick], -1.0)
        placed = (pos_ii[pick] <= places[pick]).mean()
        return (f"n{int(pick.sum()):<5} placed {placed:.0%} · EW ROI {(win + plc).mean() / 2:+.1%}"
                f" (win part {win.mean():+.1%}, place part {plc.mean():+.1%})")
    for slab, mask in (("random", exam & samp), ("all", exam)):
        out.append(f"  every runner {slab:6} " + ew_line(mask & (fs <= 50)))
    for gap in (0.0, 0.10, 0.20):
        for slab, mask in (("random", exam & samp), ("all", exam)):
            pick = mask & (pb * fs >= 1 + gap) & (fs <= 50)
            if pick.sum() >= 20:
                out.append(f"  ours gap ≥{gap:.0%} {slab:6} " + ew_line(pick))
    out.append("  ours gap ≥10% (all) by each-way terms:")
    for lab, m in (("2 places (5-7 ran)", places == 2), ("3 places, 8-11 ran", (places == 3) & (fld_ii <= 11)),
                   ("3 places, hcap 12-15", (places == 3) & (fld_ii >= 12)), ("4 places, hcap 16+", places == 4)):
        pick = exam & m & (pb * fs >= 1.10) & (fs <= 50)
        if pick.sum() >= 10:
            out.append(f"    {lab:20} " + ew_line(pick))
    out += _track_bias_section(d, flat, offs, ii, keep, w, y, fs, pb, price[ii], exam, samp)
    out.append("")
    out.append("Biggest factor weights in the form odds (×odds of winning):")
    top = np.argsort(-np.abs(w))[:12]
    for j in top:
        out.append(f"  ×{math.exp(w[j]):.2f}  {d.names[keep[j]]}")
    rpr = [(math.exp(w[j]), d.names[keep[j]]) for j in range(T)
           if any(k in d.names[keep[j]] for k in ("FRESH", "COMEBACK", "WIN MARK", "CLAIMER ×", "STABLE JOCKEY", "SERIAL PLACER",
                                                     "FANCIED FLOP", "TRIP MOVE", "OTHER CODE", "SEASON END", "BEAT FRANKERS", "2ND RUN BACK", "SINCE LAST WIN", "NOVICE CHASER", "PEDIGREE"))]
    if rpr:
        out.append("\nHARRY'S NEW FACTORS - fresh record, comeback flop, win-mark race hot (×odds of winning, others equal):")
        for x, nm in sorted(rpr, key=lambda z: z[1]):
            out.append(f"  ×{x:.2f}  {nm}")
    out.append(f"\n(collect+fit {t_fit - t0:.0f}s · total {time.time() - t0:.0f}s)")
    return "\n".join(out)


def _sp_vs_bsp(fs, sp, bsp, y, exam, pb, cb) -> list[str]:
    """Bookie SP vs Betfair SP: how much bigger is BSP (after 2% commission) and what our value picks return at each."""
    has = exam & (sp > 1) & (bsp > 1) & (bsp <= 50)
    hc = np.array(["handicap" in str(c) and "non-handicap" not in str(c) for c in cb]) if cb is not None else has
    live = has & (pb * fs >= 1.10) & (fs >= 5) & (fs <= 20) & hc

    def roi(m, px, comm):
        return f"{np.where(y[m] > 0, (px[m] - 1) * (1 - comm), -1.0).mean():+.1%}" if m.sum() else "-"
    out = ["", "BOOKIE SP vs BETFAIR SP (exam runners with both). BSP shown after 2% commission:"]
    for lo, hi, lab in ((1, 3, "under 2/1"), (3, 5, "2/1-4/1"), (5, 10, "4/1-9/1"), (10, 20, "9/1-19/1"), (20, 51, "20/1+")):
        m = has & (sp >= lo) & (sp < hi)
        if m.sum() >= 50:
            ratio = np.median(1 + (bsp[m] - 1) * 0.98) / np.median(sp[m])
            out.append(f"  SP {lab:9} n{int(m.sum()):<6} BSP (net) is {ratio - 1:+.0%} bigger than SP (median) · "
                       f"back all at SP {roi(m, sp, 0)} · at BSP {roi(m, bsp, 0.02)}")
    out.append(f"  THE LIVE RULE picks n{int(live.sum())}: at bookie SP {roi(live, sp, 0)} · at BSP {roi(live, bsp, 0.02)} · "
               f"at the night-before price {roi(live, fs, 0)}")
    # Harry's theory: when SP and BSP agree, the horse has a good chance - our value picks by gap vs normal
    gap = np.where(has, (1 + (bsp - 1) * 0.98) / np.where(sp > 1, sp, 1) - 1, 0.0)
    rel = np.zeros_like(gap)
    for lo, hi in ((1, 3), (3, 5), (5, 10), (10, 20), (20, 51)):
        m = has & (sp >= lo) & (sp < hi)
        if m.sum():
            rel[m] = gap[m] - np.median(gap[m])
    out.append("  OUR VALUE PICKS by the SP/BSP gap compared with normal for their price (live rule):")
    for lo, hi, lab in ((-9, -0.03, "CLOSER than normal (3%+)"), (-0.03, 0.03, "about normal"),
                        (0.03, 99, "WIDER than normal (3%+)")):
        m = live & (rel >= lo) & (rel < hi)
        if m.sum() >= 20:
            out.append(f"    {lab:26} n{int(m.sum()):<5} won {y[m].mean():.0%} · at night-before price {roi(m, fs, 0)} · "
                       f"at bookie SP {roi(m, sp, 0)} · at BSP {roi(m, bsp, 0.02)}")
    return out


def _lay_section(fs, bsp, y, exam, samp, pb, line, cb, pf) -> list[str]:
    """Lay at BSP the horses the market rates higher than we do. Our blended odds lean on the market, so
    small gaps; the form-only odds disagree far more, so big gaps. Profit per £1 lay stake: +0.98 if it
    loses, -(BSP-1) if it wins. ROI shown per £1 of liability."""
    ok = (bsp > 1) & (bsp <= 50)

    def lay(pick):
        n = int(pick.sum())
        if n < 30:
            return f"n{n} (too few)"
        pl = np.where(y[pick] > 0, -(bsp[pick] - 1), 0.98)
        liab = (bsp[pick] - 1).sum()
        return (f"n{n:<5} lost {1 - y[pick].mean():.0%} · P/L per £1 stake {pl.mean():+.3f} · "
                f"ROI on liability {pl.sum() / liab:+.1%} · {line(pick, exam).split(' · ', 2)[-1]}")
    out = ["", "LAY AT BSP the horses the market likes more than we do (exam). 'vs same price' BELOW 1 = good lay.",
           "  gap = how much bigger OUR price is than the bookie's first-show price"]
    tests = [("OUR ODDS", pb, (0.05, 0.10, 0.15, 0.20)), ("FORM ODDS ONLY", pf, (0.50, 1.00, 2.00, 3.00))]
    for lab, p, gaps in tests:
        out.append(f"  {lab}:")
        for gap in gaps:
            for slab, mask in (("random", exam & samp), ("all", exam)):
                pick = mask & ok & (p * fs <= 1 / (1 + gap))
                out.append(f"    ≥{gap:.0%} bigger {slab:6} " + lay(pick))
    for lab, p, gap in (("OUR ODDS ≥10%", pb, 0.10), ("FORM ODDS ≥100%", pf, 1.00)):
        out.append(f"  {lab} bigger (all), by BSP - short ones keep the liability small:")
        for lo, hi, blab in ((1, 2.5, "under 6/4"), (2.5, 4, "6/4-3/1"), (4, 7, "3/1-6/1"), (7, 12, "6/1-11/1"),
                             (12, 51, "11/1+")):
            pick = exam & ok & (p * fs <= 1 / (1 + gap)) & (bsp > lo) & (bsp <= hi)
            out.append(f"    {blab:9} " + lay(pick))
        if cb is not None:
            for clab in sorted(set(cb)):
                pick = exam & ok & (p * fs <= 1 / (1 + gap)) & (cb == clab)
                if pick.sum() >= 30:
                    out.append(f"    {clab:26} " + lay(pick))
    return out

def _still_value(fs, pb, bsp, mv, y, exam, has, hc, line) -> list[str]:
    """Is the price STILL bigger than ours near the off? Decide on the 10-min Betfair price (a bot can see it),
    pay at that price and at BSP. Also every exam runner, not just the night-before list."""
    p10 = np.where(has, bsp / (1 + np.nan_to_num(mv)), 0.0)

    def roi(pick, px):
        return f"{np.where(y[pick] > 0, (px[pick] - 1) * 0.98, -1.0).mean():+.1%}" if pick.sum() else "-"

    def row(lab, pick):
        if pick.sum() < 20:
            return f"    {lab:34} n{int(pick.sum())} (too few)"
        return (f"    {lab:34} " + line(pick, exam).split(" · ROI")[0] + f" · ROI at 10-min {roi(pick, p10)}"
                f" · at BSP {roi(pick, bsp)}")
    r10 = pb * p10  # >1 = the 10-min Betfair price is bigger than our price
    rb = pb * bsp
    listed = exam & has & (pb * fs >= 1.10) & (fs <= 50)
    live = listed & hc & (fs >= 5) & (fs <= 20)
    bands = ((0, 0.9, "10-min price 10%+ BELOW ours"), (0.9, 1.0, "0-10% below ours"),
             (1.0, 1.1, "0-10% above ours"), (1.1, 1.25, "10-25% above ours"), (1.25, 99, "25%+ above ours"))
    out = ["", "  IS IT STILL VALUE AT THE OFF? Value picks split by the Betfair 10-min price vs OUR price "
           "(a bot can see this; BSP split shown below for comparison):"]
    for lab, base in (("all value picks", listed), ("THE LIVE RULE", live)):
        out.append(f"  {lab}:")
        for lo, hi, blab in bands:
            out.append(row(blab, base & (r10 >= lo) & (r10 < hi)))
        out.append(row("STILL 10%+ above ours at 10 min", base & (r10 >= 1.10)))
        out.append(row("  ...and not backed 10%+ after", base & (r10 >= 1.10) & (mv > -0.10 / 1.10)))
        out.append(row("BSP 10%+ above ours (hindsight)", base & (rb >= 1.10)))
    dr = np.where(fs > 0, p10 / np.where(fs > 0, fs, 1) - 1, 0.0)  # 10-min Betfair price vs the bookie's opening price
    late_ok = mv > -0.10 / 1.10
    out.append("  DRIFT FROM THE BOOKIE'S OPENING PRICE to the Betfair 10-min price (Betfair carries no bookie margin, "
               "so ~+10% is 'no change'):")
    for lab, base in (("all value picks", listed), ("THE LIVE RULE", live)):
        out.append(f"  {lab}:")
        for lo, hi, blab in ((-9, -0.2, "shortened 20%+"), (-0.2, 0.0, "shortened 0-20%"), (0.0, 0.1, "0-10% bigger"),
                             (0.1, 0.2, "10-20% bigger"), (0.2, 0.4, "20-40% bigger"), (0.4, 99, "40%+ bigger")):
            out.append(row(blab, base & (dr >= lo) & (dr < hi)))
        out.append(row("UNDER 20% drift (your rule)", base & (dr < 0.2)))
        out.append(row("  ...and not backed 10%+ after", base & (dr < 0.2) & late_ok))
        out.append(row("20%+ drift (excluded)", base & (dr >= 0.2)))
    out.append("  NO night-before list - ANY exam runner, 4/1-19/1, 10-min Betfair price 10%+ above ours:")
    anyr = exam & has & (p10 >= 5) & (p10 <= 20)
    out.append(row("handicaps", anyr & hc & (r10 >= 1.10)))
    out.append(row("all races", anyr & (r10 >= 1.10)))
    return out


def _who_gets_backed(d, ii, fs, pb, bsp, mv, y, exam, has, hc, min_n: int = 40, drift: bool = False) -> list[str]:
    """Can we tell the night before which value picks the market will back hard (Betfair 10-min price 20%+
    shorter than the bookie's opening price)? Find markers on the FIRST half of the exam, check them on the
    SECOND half they weren't chosen on. Markers = the model's own factors + edge / price / class / field size."""
    flat, offs, *_ = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)[ii]
    p10 = np.where(has, bsp / (1 + np.nan_to_num(mv)), 0.0)
    live = exam & has & (pb * fs >= 1.10) & (fs >= 5) & (fs <= 20) & hc
    idx = np.where(live)[0]
    if len(idx) < 200:
        return ["", f"  WHO GETS BACKED: only {len(idx)} picks - too few"]
    # 'backed' = the event we look for: backed hard (20%+ shorter), or with drift=True a BIG DRIFT (40%+ bigger)
    backed = ((p10 / fs - 1) >= 0.40) if drift else ((p10 / fs - 1) <= -0.20)
    cut = int(np.median(day[idx]))
    first, second = idx[day[idx] <= cut], idx[day[idx] > cut]

    def marks(j):
        i = ii[j]
        m = {d.names[t] for t in flat[offs[i]:offs[i + 1]] if not d.names[t].startswith("price =")}
        e = pb[j] * fs[j] - 1
        m.add("EDGE " + ("10-20%" if e < .2 else "20-30%" if e < .3 else "30%+"))
        m.add("PRICE " + ("4/1-7/1" if fs[j] < 8 else "7/1-11/1" if fs[j] < 12 else "11/1-19/1"))
        m.add("CLASS " + str(d.cband[i]))
        return m
    mk = {j: marks(j) for j in idx}

    def stats(js):
        js = np.array(js, dtype=int)
        if len(js) == 0:
            return 0, 0.0, 0.0, 0.0
        r_night = np.where(y[js] > 0, fs[js] - 1, -1.0).mean()
        r_bsp = np.where(y[js] > 0, (bsp[js] - 1) * 0.98, -1.0).mean()
        return len(js), backed[js].mean(), r_night, r_bsp
    b1 = backed[first].mean()
    b2 = backed[second].mean()
    cnt: dict = {}
    for j in first:
        for m in mk[j]:
            cnt.setdefault(m, []).append(j)
    cands = [(len([j for j in js if backed[j]]) / len(js), m) for m, js in cnt.items() if len(js) >= min_n]
    cands.sort(reverse=True)
    what = ("WHO DRIFTS? (Harry: the ones to axe) · drifted big (Betfair 10-min 40%+ BIGGER than the night-before"
            " price)" if drift else "WHO GETS BACKED? · backed hard (Betfair 10-min 20%+ under the opening price)")
    out = ["", f"  {what} · live-rule picks: {len(idx)} · {backed[idx].mean():.0%} of them. Markers found on the 1st half (to {cut // 10000}-{cut // 100 % 100:02d}-{cut % 100:02d}), checked on the 2nd.",
           f"    base rate: 1st half {b1:.0%} · 2nd half {b2:.0%}",
           f"    marker                                          1st half: n {'drift' if drift else 'backed'}  |  2nd half: n {'drift' if drift else 'backed'} · ROI night-before · at BSP"]

    def fmt(name, a, b):
        return (f"    {name[:48]:48} n{a[0]:<4} {a[1]:.0%}  |  n{b[0]:<4} {b[1]:.0%} · {b[2]:+.0%} · {b[3]:+.0%}")
    for _rate, m in cands[:12]:
        sec = [j for j in second if m in mk[j]]
        out.append(fmt(m, stats(cnt[m]), stats(sec)))
    out.append("    the plain splits (both halves together):")
    for grp in ("EDGE", "PRICE", "CLASS"):
        names = sorted({m for j in idx for m in mk[j] if m.startswith(grp)})
        for m in names:
            js = [j for j in idx if m in mk[j]]
            n, br, rn, rb = stats(js)
            if n >= 20:
                out.append(f"    {m[:48]:48} n{n:<5} {'drifted' if drift else 'backed'} {br:.0%} · ROI night-before {rn:+.0%} · at BSP {rb:+.0%}")
    return out


def _late_rule(db, d, ii, y, exam, value, live, line, d_fs=None) -> list[str]:
    """The paper bot's exact rule with REAL late prices (bflate: 10 min and 1 min before the actual off):
    skip if the 1-min price is 10%+ shorter than the 10-min price, else back - at the 1-min price or at BSP."""
    from .factors import _bfnorm, _clean_course
    from .steamers import _num
    try:
        late = {}
        for day, venue, name, p10, a10, p1, a1, bsp in db.execute(
                "SELECT day, venue, name, p10, a10, p1, a1, bsp FROM bflate WHERE day >= ?", (BLEND_END,)):
            p10, p1, bsp = _num(p10), _num(p1), _num(bsp)
            if (p10 and p1 and bsp and p10 > 1 and p1 > 1 and bsp > 1 and _num(a10) is not None and a10 <= 5
                    and _num(a1) is not None and a1 <= 2):
                late[(day, _bfnorm(venue), _bfnorm(name))] = (p10, p1, bsp)
    except Exception as e:  # noqa: BLE001
        return [f"  (1-minute test skipped: {e})"]
    n = len(ii)
    p10 = np.zeros(n)
    p1 = np.zeros(n)
    bs = np.zeros(n)
    for j, i in enumerate(ii):
        day, course, horse = d.key[i]
        hit = late.get((day, _bfnorm(_clean_course(course)), _bfnorm(horse)))
        if hit:
            p10[j], p1[j], bs[j] = hit
    has = p1 > 1

    def roi(pick, px):
        if pick.sum() == 0:
            return "-"
        return f"{np.where(y[pick] > 0, (px[pick] - 1) * 0.98, -1.0).mean():+.1%}"
    skip = has & (p1 * 1.10 <= p10)
    bet = has & ~skip
    fs_ = d_fs if d_fs is not None else None
    out = ["", f"  THE PAPER BOT'S RULE WITH REAL 1-MIN PRICES ({int((has & exam).sum()):,} exam runs with late prices)."
           " Skip if 10%+ shorter at 1 min than at 10 min:"]
    for lab, base in (("all value picks", value), ("THE LIVE RULE", live)):
        for g, m in (("BET (not backed)", bet), ("SKIP (backed 10%+)", skip), ("everything", has)):
            pick = base & m
            if pick.sum() >= 15:
                out.append(f"    {lab:16} {g:19} " + line(pick, exam).split(" · ROI")[0]
                           + f" · ROI at 1-min price {roi(pick, p1)} · at BSP {roi(pick, bs)}")
    if fs_ is not None:
        out.append("  BIG DRIFTERS from the bookie's opening price to the 1-min Betfair price (bot BETS only, live rule):")
        ratio = np.where(fs_ > 0, p1 / np.where(fs_ > 0, fs_, 1), 0)
        for lo, hi, lab in ((0, 1.5, "under 1.5x opening"), (1.5, 2.0, "1.5-2x"), (2.0, 3.0, "2-3x"),
                            (3.0, 99, "3x+ (e.g. 12/1 -> 40/1+)")):
            pick = live & bet & (ratio >= lo) & (ratio < hi)
            if pick.sum() >= 15:
                out.append(f"    {lab:26} " + line(pick, exam).split(" · ROI")[0]
                           + f" · ROI at 1-min price {roi(pick, p1)} · at BSP {roi(pick, bs)}")
            else:
                out.append(f"    {lab:26} n{int(pick.sum())} (too few)")
        for cap in (2.0, 3.0):
            pick = live & bet & (ratio < cap)
            out.append(f"    BOT RULE + skip if {cap:.0f}x+ opening  " + line(pick, exam).split(" · ROI")[0]
                       + f" · ROI at 1-min price {roi(pick, p1)} · at BSP {roi(pick, bs)}")
        pick = live & bet & (p1 <= 31)
        out.append("    BOT RULE + skip if over 30/1 at 1 min " + line(pick, exam).split(" · ROI")[0]
                   + f" · ROI at 1-min price {roi(pick, p1)} · at BSP {roi(pick, bs)}")
    return out


SHARPEN = True  # run the sharpening comparison inside valuetest (LightGBM is skipped if not installed)


def _harry_section(d, flat, offs, ii, y, bsp, fs, pb, exam, samp) -> list[str]:
    """Harry's ideas straight from the data: every 2025-26 priced runner with each token - does it win more or less
    than its BSP says (A/E vs BSP) and the ROI at BSP; plus our live-rule picks with it at the night-before price."""
    want = [j for j, nm in enumerate(d.names) if any(k in nm for k in ("FRESH", "COMEBACK", "WIN MARK", "CLAIMER ×", "STABLE JOCKEY", "SERIAL PLACER",
                                                     "FANCIED FLOP", "TRIP MOVE", "OTHER CODE", "SEASON END", "BEAT FRANKERS", "2ND RUN BACK", "SINCE LAST WIN", "NOVICE CHASER", "PEDIGREE"))]
    if not want:
        return []
    n = len(ii)
    has = {j: np.zeros(n, bool) for j in want}
    wset = set(want)
    for r, i in enumerate(ii):
        for tok in flat[offs[i]:offs[i + 1]]:
            if tok in wset:
                has[int(tok)][r] = True
    cb = np.array(d.cband, dtype=object)[ii] if d.cband else np.array([""] * n, dtype=object)
    hc = np.array(["handicap" in c and "non-handicap" not in c for c in cb])
    live = hc & (fs >= 5) & (fs <= 20) & (pb * fs >= 1.10)
    ok = bsp > 1
    out = ["", "HARRY'S IDEAS - every priced runner Mar 2025 on with the factor: A/E vs BSP (above 1 = wins more than its"
           " price says) · ROI at BSP · and OUR live-rule picks with it (night-before price / BSP):"]
    for j in sorted(want, key=lambda j: d.names[j]):
        m = has[j] & ok
        if m.sum() < 30:
            continue
        ae = y[m].sum() / max((1 / bsp[m]).sum(), 1e-9)
        rb = np.where(y[m] > 0, (bsp[m] - 1) * 0.98, -1.0).mean()
        pk = m & live
        extra = ""
        if pk.sum() >= 10:
            extra = (f" · our picks n{int(pk.sum())} night-before {np.where(y[pk] > 0, fs[pk] - 1, -1.0).mean():+.0%}"
                     f" BSP {np.where(y[pk] > 0, (bsp[pk] - 1) * 0.98, -1.0).mean():+.0%}")
        out.append(f"  {d.names[j][:78]:78} n{int(m.sum()):<5} A/E {ae:.2f} · BSP {rb:+.0%}{extra}")
    return out


def _gbm_form(design, codes_note="") -> tuple[np.ndarray | None, str]:
    """LightGBM on the same factor tokens: learns combinations the additive model can't. Trained on the same
    pre-Mar-2025 races, scores turned into each race's chances with a softmax, like the form odds."""
    rows, cols, tr_idx, r2, c2, te_idx, te_rs, T, won, n_all = design
    try:
        import lightgbm as lgb
        from scipy.sparse import csr_matrix
    except ImportError:
        return None, "LightGBM not installed (pip install lightgbm scipy) - skipped"
    t0 = time.time()
    Xtr = csr_matrix((np.ones(len(rows), dtype=np.float32), (rows, cols)), shape=(len(tr_idx), T))
    Xte = csr_matrix((np.ones(len(r2), dtype=np.float32), (r2, c2)), shape=(len(te_idx), T))
    params = {"objective": "binary", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 300,
              "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 10.0,
              "num_threads": 2, "verbose": -1}
    bst = lgb.train(params, lgb.Dataset(Xtr, label=won[tr_idx].astype(np.float32)), num_boost_round=400)
    raw = bst.predict(Xte, raw_score=True)
    p = np.zeros(n_all)
    p[te_idx] = _softmax_by_race(raw, te_rs)
    return p, f"LightGBM trained on {len(tr_idx):,} runs in {time.time() - t0:.0f}s"


def _sharpen_section(d, ii, y, fs, fs_med, pform, bsp, blend, exam, samp, design) -> list[str]:
    """Current model vs consensus price vs segment blends vs LightGBM, judged on the 2026 exam:
    accuracy (log-loss vs BSP) and the live rule's ROI at the night-before price and at BSP."""
    n = len(ii)
    cb = np.array(d.cband, dtype=object)[ii] if d.cband else np.array(["?"] * n, dtype=object)
    hc = np.array(["handicap" in c and "non-handicap" not in c for c in cb])
    seg = np.where([str(c).startswith("Ireland") for c in cb], 0,
                   np.where([str(c).startswith(("Class 1", "Class 3")) for c in cb], 1, 2))
    pbsp = np.clip(1 / bsp, 1e-4, 0.98)

    def blend_fit(price_for_blend, pf, by_seg=False):
        X = np.column_stack([_logit(1 / price_for_blend), _logit(np.clip(pf, 1e-6, 0.98))])
        if not by_seg:
            return _pred(_logistic(X[blend], y[blend]), X)
        out = np.zeros(n)
        for g in (0, 1, 2):
            m = seg == g
            wt = _logistic(X[blend & m], y[blend & m]) if (blend & m).sum() >= 300 else _logistic(X[blend], y[blend])
            out[m] = _pred(wt, X[m])
        return out

    variants = []
    pb = blend_fit(fs, pform)
    variants.append(("CURRENT (best price blend, edge vs best)", pb, pb * fs))
    pc = blend_fit(fs_med, pform)
    variants.append(("CONSENSUS (median price blend, edge vs median)", pc, pc * fs_med))
    variants.append(("CURRENT + must ALSO be 10%+ vs the median", pb, np.minimum(pb * fs, pb * fs_med)))
    ps = blend_fit(fs, pform, by_seg=True)
    variants.append(("SEGMENT BLENDS (Ireland / Class 1-3 / Class 4-7)", ps, ps * fs))
    pg_all, note = _gbm_form(design)
    if pg_all is not None:
        pg = pg_all[ii]
        pgb = blend_fit(fs, pg)
        variants.append(("LIGHTGBM form + blend", pgb, pgb * fs))
        pgc = blend_fit(fs_med, pg)
        variants.append(("LIGHTGBM + CONSENSUS", pgc, pgc * fs_med))
        pmix = blend_fit(fs, 0.5 * pform + 0.5 * pg)
        variants.append(("AVERAGE of both form models + blend", pmix, pmix * fs))
    out = ["", "SHARPENING TEST - 2026 exam. Log-loss: lower = sharper (BSP is the target). Live rule = handicap,"
           " best price 4/1-19/1, edge 10%+. ROI at the night-before BEST price and at BSP:",
           f"  ({note})",
           f"  BSP log-loss: all {_ll(pbsp[exam], y[exam]):.5f} · random {_ll(pbsp[exam & samp], y[exam & samp]):.5f}"
           f" · bookie best price alone {_ll(np.clip(1 / fs[exam], 1e-4, .98), y[exam]):.5f}"]

    def roi(m, px):
        return np.where(y[m] > 0, px[m] - 1, -1.0).mean() if m.sum() else 0.0

    for lab, p, edge in variants:
        pick = exam & hc & (fs >= 5) & (fs <= 20) & (edge >= 1.10)
        rs = pick & samp
        bspm = pick & (bsp > 1)
        out.append(f"  {lab}")
        out.append(f"     log-loss all {_ll(p[exam], y[exam]):.5f} · random {_ll(p[exam & samp], y[exam & samp]):.5f}"
                   f" · picks n{int(pick.sum())} won {int(y[pick].sum())} · night-before {roi(pick, fs):+.1%}"
                   f" · BSP {np.where(y[bspm] > 0, (bsp[bspm] - 1) * 0.98, -1.0).mean() if bspm.sum() else 0:+.1%}"
                   f" · random sample n{int(rs.sum())} night-before {roi(rs, fs):+.0%}"
                   f" BSP {np.where(y[rs] > 0, (bsp[rs] - 1) * 0.98, -1.0).mean() if rs.sum() else 0:+.0%}")
    return out


def _full_rule_by_period(db, d, ii, y, fs, pb, samp=None) -> list[str]:
    """The whole bot rule (value pick, live rule, not backed 10%+ in the last 10 min, 30/1 or shorter at 1 min)
    over every month with bookie prices AND late Betfair prices - Mar 2025 on. Mar-Dec 2025 is the blend
    period (the blend's 2 weights were fitted there, the form model wasn't), so it is marked."""
    from .factors import _bfnorm, _clean_course
    from .steamers import _num
    try:
        late = {}
        for day, venue, name, p10, a10, p1, a1, bsp in db.execute(
                "SELECT day, venue, name, p10, a10, p1, a1, bsp FROM bflate WHERE day >= ?", (FIT_END,)):
            p10, p1, bsp = _num(p10), _num(p1), _num(bsp)
            if (p10 and p1 and bsp and p10 > 1 and p1 > 1 and bsp > 1 and _num(a10) is not None and a10 <= 5
                    and _num(a1) is not None and a1 <= 2):
                late[(day, _bfnorm(venue), _bfnorm(name))] = (p10, p1, bsp)
    except Exception as e:  # noqa: BLE001
        return ["", f"(full-rule-by-period skipped: {e})"]
    n = len(ii)
    p10, p1, bs = np.zeros(n), np.zeros(n), np.zeros(n)
    days = np.array([""] * n, dtype=object)
    for j, i in enumerate(ii):
        day, course, horse = d.key[i]
        days[j] = day
        hit = late.get((day, _bfnorm(_clean_course(course)), _bfnorm(horse)))
        if hit:
            p10[j], p1[j], bs[j] = hit
    hc = np.array(["handicap" in c and "non-handicap" not in c for c in d.cband])[ii] if d.cband else np.ones(n, bool)
    base = (p1 > 1) & (pb * fs >= 1.10) & (fs >= 5) & (fs <= 20) & hc
    rules = (("all our picks at BSP", base), ("+ skip backed 10%+ late", base & (p1 * 1.10 > p10)),
             ("+ skip over 30/1 (FULL BOT)", base & (p1 * 1.10 > p10) & (p1 <= 31)))

    def stat(pick):
        k = int(pick.sum())
        if k < 15:
            return f"n{k} (too few)"
        w = int((y[pick] > 0).sum())
        r1 = np.where(y[pick] > 0, (p1[pick] - 1) * 0.98, -1.0)
        rb = np.where(y[pick] > 0, (bs[pick] - 1) * 0.98, -1.0)
        return f"n{k:<5} won {w:<4} · at 1-min {r1.mean():+.1%} · at BSP {rb.mean():+.1%} · {rb.sum():+.0f}pt"
    periods = (("Mar-Jun 2025 (blend)", "2025-03", "2025-07"), ("Jul-Dec 2025 (blend)", "2025-07", "2026-01"),
               ("Jan-Jun 2026 (exam)", "2026-01", "2026-07"), ("Jul-Dec 2026 (exam)", "2026-07", "2027-01"))
    out = ["", "THE FULL BOT RULE OVER EVERY MONTH WITH LATE PRICES (bookie prices only go back to Mar 2025). "
           "Blend months: the 2 blend weights were fitted there, so a touch flattering:"]
    for lab, m in rules:
        out.append(f"  {lab}:")
        for plab, a, b in periods:
            out.append(f"    {plab:22} " + stat(m & (days >= a) & (days < b)))
        out.append(f"    {'ALL Mar 2025 on':22} " + stat(m))
    if samp is not None:
        full = rules[2][1]
        out.append("  RANDOM SAMPLE CHECK - bookie prices were fetched for 'core angle' horses + a random 1-in-15 of the rest."
                   " The random ones are what the LIVE bot (every value pick) really looks like:")
        for lab, m in (("FULL BOT, random sample only", full & samp), ("FULL BOT, core-angle horses", full & ~samp),
                       ("no skips, random sample only", base & samp), ("30/1 cap only, random sample", base & (p1 <= 31) & samp)):
            out.append(f"    {lab:32} " + stat(m) + f" · exam only {stat(m & (days >= BLEND_END[:7]))}")
    out += _core_mark_section(d, ii, y, fs, bs, days, base & (p1 <= 31), samp)
    out += _todays_bot_section(d, ii, y, fs, pb, bs, p1, p10, days, base, samp)
    out += _bot_filters(db, d, ii, y, fs, pb, bs, p1, p10, days, base & (p1 <= 31), samp)
    gap = pb * fs
    core = (p1 > 1) & (fs >= 5) & (fs <= 20) & hc
    late_ok, cap = p1 * 1.10 > p10, p1 <= 31
    out.append("  EDGE CUT-OFF (our price at least X% under the bookie's first show), FULL BOT rule, Mar 2025 on:")
    for e in (0.0, 0.05, 0.075, 0.10, 0.15, 0.20):
        m = core & (gap >= 1 + e) & late_ok & cap
        out.append(f"    edge {e:>5.1%}+             " + stat(m) + f" · exam only {stat(m & (days >= BLEND_END[:7]))}")
    for lo, hi in ((0.0, 0.05), (0.05, 0.10), (0.10, 0.20), (0.20, 9)):
        m = core & (gap >= 1 + lo) & (gap < 1 + hi) & late_ok & cap
        out.append(f"    ONLY edge {lo:.0%}-{hi:.0%}".replace("-900%", "+") + " " * 6 + stat(m))
    m = core & (gap >= 1.10) & cap
    out.append("    30/1 cap only (no late-money skip), edge 10%+ " + stat(m))
    m = core & (gap >= 1.05) & cap
    out.append("    30/1 cap only (no late-money skip), edge 5%+  " + stat(m))
    return out


def _per_race_section(d, ii, y, bs, gap, days, bot, samp) -> list[str]:
    """Several picks in one race: back them all, or only the biggest edge(s)? Profit, ROI and how bumpy it is
    (worst day, spread of daily P/L) - every loser in a multi-pick race counts."""
    rid = np.array([d.rid[i] for i in ii], dtype=object)
    pl = np.where(y > 0, (bs - 1) * 0.98, -1.0)
    idx = np.flatnonzero(bot)
    by_race: dict = {}
    for j in idx:
        by_race.setdefault(rid[j], []).append(j)
    rank = np.full(len(ii), 99)
    count = np.zeros(len(ii), int)
    for js in by_race.values():
        for k, j in enumerate(sorted(js, key=lambda j: -gap[j])):
            rank[j] = k + 1
            count[j] = len(js)

    def stat(m, lab):
        k = int(m.sum())
        if k < 15:
            return f"    {lab:34} n{k} (too few)"
        daily: dict = {}
        for j in np.flatnonzero(m):
            daily[days[j]] = daily.get(days[j], 0.0) + pl[j]
        dv = np.array(list(daily.values()))
        rs = m & samp if samp is not None else m
        extra = f" · random sample n{int(rs.sum())} {pl[rs].mean():+.0%}" if samp is not None and rs.sum() >= 15 else ""
        return (f"    {lab:34} n{k:<5} won {int((y[m] > 0).sum()):<4} · BSP {pl[m].mean():+.1%} · {pl[m].sum():+.0f}pt"
                f" · worst day {dv.min():+.0f}pt · daily swing ±{dv.std():.1f}pt{extra}")
    out = ["", "PICKS PER RACE - the full bot's bets (30/1 cap), ROI at BSP, every loser counted:"]
    out.append(stat(bot, "back them ALL"))
    out.append(stat(bot & (rank <= 2), "max 2 per race (biggest edges)"))
    out.append(stat(bot & (rank <= 1), "max 1 per race (biggest edge)"))
    out.append("  by how many of our picks were in the race:")
    out.append(stat(bot & (count == 1), "race with 1 pick"))
    out.append(stat(bot & (count == 2), "race with 2 picks"))
    out.append(stat(bot & (count >= 3), "race with 3+ picks"))
    return out


def _novice_chase_section(d, flat, offs, p_form, sp, bsp, won, race, day, fit_end, blend_end) -> list[str]:
    """Harry 16 Dec: price EVERY novice/beginners' chase (non-handicap). No bookie price sample needed - every runner
    has an SP. Blend form odds + SP on 2025 (Mar-Dec), exam 2026: accuracy vs SP, and value picks at SP / BSP.
    Plus the pedigree groups (sire kind, field make-up) on every runner since the form model's cut-off."""
    nov = [i for i, nm in enumerate(d.names) if nm.startswith("race type (all runners) = ")
           and nm.endswith(" chase") and any(w in nm.lower() for w in ("novice", "beginner", "maiden"))]
    if not nov:
        return ["", "NOVICE CHASES: no novice/beginners' chase race type found in the factors"]
    novset = set(nov)
    n_all = len(won)
    nov_all = np.zeros(n_all, bool)
    for i in np.flatnonzero(sp > 1):
        if (not (d.cband and "non-handicap" not in d.cband[i])
                and any(int(t) in novset for t in flat[offs[i]:offs[i + 1]])):
            nov_all[i] = True
    is_nov = nov_all & (day >= fit_end)
    # a DEDICATED novice chase model: trained only on novice/beginners'/maiden chases up to the cut-off
    p_ded, ded_note = _novice_model(d, flat, offs, won, race, day, nov_all, fit_end)
    blend_m, exam_m = is_nov & (day < blend_end), is_nov & (day >= blend_end)
    out = ["", f"NOVICE CHASES (Harry) - every runner in novice/beginners'/maiden chases (non-handicap) · "
               f"{', '.join(d.names[i].split(' = ')[1] for i in nov)} · market = SP (every runner has one)",
           f"  blend year (Mar-Dec 2025): {int(blend_m.sum())} runners · exam (2026): {int(exam_m.sum())} runners"]
    if blend_m.sum() < 200 or exam_m.sum() < 200:
        return out + ["  too few runners for a fair test"]
    y = won[exam_m].astype(float)
    p_sp = np.clip(1 / sp[exam_m], 1e-4, 0.98)
    out.append(f"  {ded_note}")

    def X(m, pf):
        return np.column_stack([_logit(1 / sp[m]), _logit(np.clip(pf[m], 1e-4, 0.98))])
    res = {}
    for lab, pf in (("GENERAL jumps model", p_form), ("DEDICATED novice chase model", p_ded)):
        if pf is None:
            continue
        wb = _logistic(X(blend_m, pf), won[blend_m].astype(float))
        res[lab] = _pred(wb, X(exam_m, pf))
        out.append(f"  {lab:29} accuracy 2026: form only {_ll(np.clip(pf[exam_m], 1e-4, 0.98), y):.4f} · "
                   f"form + SP {_ll(res[lab], y):.4f} vs SP alone {_ll(p_sp, y):.4f} · form weight {wb[2]:+.2f}"
                   " (0 or below = adds nothing)")
    # Harry: accuracy isn't the point - where the MODEL'S OWN price (no SP mixed in) is well shorter than SP, does
    # backing those make money? Both years (2025 + 2026 - neither model saw them), at SP and BSP.
    all_m = is_nov
    out.append("  ROI test - back when the model's OWN price (form only) is X% shorter than SP. 2025 + 2026, at SP · BSP:")
    for lab, pf in (("general", p_form), ("dedicated", p_ded)):
        if pf is None:
            continue
        q = np.clip(pf, 1e-4, 0.98)
        for lo, hi, plab in ((1.0, 1000, "any price"), (3.0, 11.0, "2/1-10/1"), (11.0, 51.0, "10/1-50/1")):
            for gap in (1.25, 1.5, 2.0):
                m = all_m & (q * sp >= gap) & (sp >= lo) & (sp < hi)
                k = int(m.sum())
                if k < 20:
                    continue
                r_sp = np.where(won[m] > 0, sp[m] - 1, -1.0)
                hb = m & (bsp > 1)
                r_b = np.where(won[hb] > 0, (bsp[hb] - 1) * 0.98, -1.0)
                yrs = " · ".join(f"{y}: n{int((m & (day // 10000 == y)).sum())} "
                                 f"{np.where(won[m & (day // 10000 == y)] > 0, sp[m & (day // 10000 == y)] - 1, -1.0).mean():+.0%}"
                                 for y in (2025, 2026) if (m & (day // 10000 == y)).sum() >= 10)
                out.append(f"    {lab:9} {plab:10} {gap - 1:>4.0%}+ shorter: n{k:<4} won {int(won[m].sum()):<3} · SP "
                           f"{r_sp.mean():+.0%} · BSP {r_b.mean() if hb.sum() else float('nan'):+.0%} · by year {yrs}")
    p_ours = res.get("DEDICATED novice chase model", res.get("GENERAL jumps model"))
    spx, bx = sp[exam_m], bsp[exam_m]
    for lo, hi, lab in ((1.0, 1000, "every price"), (5.0, 20.0, "4/1-19/1")):
        for gap in (1.10, 1.25):
            m = (p_ours * spx >= gap) & (spx >= lo) & (spx <= hi)
            k = int(m.sum())
            if k < 15:
                continue
            r_sp = np.where(y[m] > 0, spx[m] - 1, -1.0).mean()
            hb = m & (bx > 1)
            r_b = np.where(y[hb] > 0, (bx[hb] - 1) * 0.98, -1.0).mean() if hb.sum() >= 15 else float("nan")
            out.append(f"  value {lab:11} gap {gap - 1:.0%}+: n{k:<4} won {int(y[m].sum()):<3} · at SP {r_sp:+.0%} · "
                       f"at BSP {r_b:+.0%} (n{int(hb.sum())})")
    # pedigree groups on every novice chase runner since the cut-off (A/E vs SP)
    out.append("  PEDIGREE groups, every novice chase runner 2025-26 (A/E vs SP; above 1 = wins more than SP says):")
    ped = {}
    for i in np.flatnonzero(is_nov):
        for t in flat[offs[i]:offs[i + 1]]:
            nm = d.names[t]
            if nm.startswith("PEDIGREE") or nm.startswith("NOVICE CHASER"):
                ped.setdefault(nm, []).append(i)
    for nm in sorted(ped):
        js = np.array(ped[nm])
        if len(js) < 40:
            continue
        ae = won[js].sum() / (1 / sp[js]).sum()
        roi = np.where(won[js] > 0, sp[js] - 1, -1.0).mean()
        out.append(f"    {nm[:78]:78} n{len(js):<5} A/E {ae:.2f} · at SP {roi:+.0%}")
    return out


def _novice_model(d, flat, offs, won, race, day, nov_all, fit_end, min_count: int = 40):
    """Conditional logit trained ONLY on novice/beginners'/maiden chase races before the cut-off. Returns form
    probabilities for every novice chase runner after it (softmax within each race), and a note with its size and
    strongest factors."""
    tr = np.flatnonzero(nov_all & (day < fit_end))
    te = np.flatnonzero(nov_all & (day >= fit_end))
    if len(tr) < 2000 or len(te) < 200:
        return None, f"DEDICATED model: too few novice chase runners to train ({len(tr)})"

    def grouped(idx):
        idx = idx[np.lexsort((idx, race[idx]))]
        r = race[idx]
        st = np.flatnonzero(np.r_[True, r[1:] != r[:-1]])
        return idx, st
    tr, tr_st = grouped(tr)
    ok = np.add.reduceat(won[tr], tr_st) == 1  # races with exactly one winner among our runners
    sizes = np.diff(np.append(tr_st, len(tr)))
    tr = np.concatenate([tr[tr_st[k]:tr_st[k] + sizes[k]] for k in np.flatnonzero(ok)])
    tr, tr_st = grouped(tr)
    run_of = np.repeat(np.arange(len(won)), np.diff(offs))
    in_tr = np.zeros(len(won), bool)
    in_tr[tr] = True
    cnt = np.bincount(flat[in_tr[run_of]], minlength=len(d.names))
    keep = np.array([i for i in np.flatnonzero(cnt >= min_count) if not d.names[i].startswith("price =")
                     and not d.names[i].startswith("race type (all runners)")], dtype=int)
    kc = np.full(len(d.names), -1)
    kc[keep] = np.arange(len(keep))
    rows, cols = _design(d, tr, kc, flat, offs)
    w = fit_form(rows, cols, len(tr), len(keep), won[tr], tr_st)
    te, te_st = grouped(te)
    r2, c2 = _design(d, te, kc, flat, offs)
    p = np.zeros(len(won))
    p[te] = _softmax_by_race(_scores(r2, c2, len(te), w), te_st)
    top = sorted(range(len(keep)), key=lambda j: -abs(w[j]))[:10]
    note = (f"DEDICATED novice chase model: trained on {len(tr):,} novice chase runners (2016 - cut-off), "
            f"{len(keep)} factors. Strongest: " + " | ".join(f"×{math.exp(w[j]):.2f} {d.names[int(keep[j])][:55]}"
                                                            for j in top))
    return p, note


def _track_bias_section(d, flat, offs, ii, keep, w, y, fs, pb, bsp, exam, samp) -> list[str]:
    """Harry 15 Dec: TRACK BIAS (course x going x running style). Strongest learned biases, and our value picks on
    the exam split by whether the track bias was FOR or AGAINST them (sum of their TRACK BIAS weights)."""
    pos = {int(t): j for j, t in enumerate(keep)}
    tb = [j for j, t in enumerate(keep) if d.names[int(t)].startswith("TRACK BIAS")]
    if not tb:
        return ["", "TRACK BIAS: no tokens (needs running styles in the index)"]
    out = ["", f"TRACK BIAS (Harry) - {len(tb)} track/going/style combinations learned. Strongest:"]
    for j in sorted(tb, key=lambda j: -abs(w[j]))[:12]:
        out.append(f"  ×{math.exp(w[j]):.2f}  {d.names[int(keep[j])]}")
    score = np.zeros(len(ii))
    for k, i in enumerate(ii):
        for t in flat[offs[i]:offs[i + 1]]:
            j = pos.get(int(t))
            if j is not None and d.names[int(t)].startswith("TRACK BIAS"):
                score[k] += w[j]
    pick = exam & (pb * fs >= 1.10) & (fs >= 5) & (fs <= 20)
    out.append("  our value picks on the exam (gap 10%+, 4/1-19/1) by the track bias on them (night-before / BSP):")
    for lab, m in (("bias FOR us (×1.10+)", score >= math.log(1.10)), ("neutral", np.abs(score) < math.log(1.10)),
                   ("bias AGAINST us (×0.91-)", score <= -math.log(1.10))):
        for slab, mm in (("all", pick & m), ("random", pick & m & samp)):
            k = int(mm.sum())
            if k < 15:
                continue
            rn = np.where(y[mm] > 0, fs[mm] - 1, -1.0).mean()
            rb = np.where(y[mm] > 0, (bsp[mm] - 1) * 0.98, -1.0).mean()
            out.append(f"    {lab:26} {slab:6} n{k:<4} won {int(y[mm].sum()):<3} night-before {rn:+.0%} · BSP {rb:+.0%}")
    return out


def _todays_bot_section(d, ii, y, fs, pb, bs, p1, p10, days, base, samp=None) -> list[str]:
    """The bot EXACTLY as it runs today: every skip in bspbot.decide (Class 1-2, edge 30%+, comeback flop, claimer,
    big trip change, fit flop, never travelled, drifter 1.5x+ the night-before price, over 30/1), flags rebuilt
    from the factors. What each skip cut, and what's left, by year, at BSP and the night-before price."""
    from .bspbot import decide
    from .values import flags
    flat, offs, *_ = d.arrays()
    n = len(ii)
    cb = np.array(d.cband, dtype=object)[ii] if d.cband else np.array(["?"] * n, dtype=object)
    gap = pb * fs
    dec = np.array([""] * n, dtype=object)
    for j, i in enumerate(ii):
        if not base[j]:
            continue
        toks = {d.names[t] for t in flat[offs[i]:offs[i + 1]]}
        cls = "C1" if str(cb[j]).startswith("Class 1-2") else "C4"
        dec[j] = decide(p10[j] if p10[j] > 1 else None, p1[j], gap[j] - 1, cls, "|".join(flags({"toks": toks})), fs[j])
    y25, y26 = (days >= "2025-03") & (days < "2026-01"), days >= "2026-01"

    def st(m):
        k = int(m.sum())
        if k < 10:
            return f"n{k:<4}"
        rb = np.where(y[m] > 0, (bs[m] - 1) * 0.98, -1.0)
        rn = np.where(y[m] > 0, fs[m] - 1, -1.0)
        return f"n{k:<4} won {int((y[m] > 0).sum()):<3} BSP {rb.mean():+5.0%} {rb.sum():+5.0f}pt · night-before {rn.mean():+5.0%}"
    names = {"bet": "KEPT (bets)", "c12": "cut Class 1-2", "edge30": "cut edge 30%+", "flop": "cut comeback flop",
             "claimer": "cut claimer", "trip": "cut big trip change", "fitflop": "cut fit flop, poor run before",
             "notrav": "cut never travelled", "drift": "cut drifter 1.5x+", "long": "cut over 30/1"}
    out = ["", "TODAY'S BOT, EVERY RULE (what each skip cut, and the bets left), at BSP:"]
    for k, lab in names.items():
        m = dec == k
        if not m.any():
            continue
        out.append(f"  {lab:30} all {st(m)}")
        out.append(f"  {'':30} 2025 {st(m & y25)} | 2026 {st(m & y26)}"
                   + (f" | random {st(m & samp)}" if samp is not None else ""))
    m = dec != ""
    out.append(f"  {'everything, no skips':30} all {st(m)}" + (f" | random {st(m & samp)}" if samp is not None else ""))
    return out


def _core_mark_section(d, ii, y, fs, bs, days, bot, samp=None) -> list[str]:
    """Harry's core angle split by how far the mark is below the last winning mark (the 7lb+ group drifted and
    lost in WHO DRIFTS). Full bot bets (30/1 cap), ROI at the night-before bookie price and at BSP, by year."""
    flat, offs, *_ = d.arrays()
    CORE = "CORE: on win mark, poor lately, conditions ok = yes"
    n = len(ii)
    core = np.zeros(n, bool)
    mark = np.array([""] * n, dtype=object)
    for j, i in enumerate(ii):
        for t in flat[offs[i]:offs[i + 1]]:
            nm = d.names[t]
            if nm == CORE:
                core[j] = True
            elif nm.startswith("mark vs last win = "):
                mark[j] = nm.split(" = ", 1)[1]

    def stat(m):
        k = int(m.sum())
        if k < 15:
            return f"n{k} (too few)"
        rn = np.where(y[m] > 0, fs[m] - 1, -1.0)
        rb = np.where(y[m] > 0, (bs[m] - 1) * 0.98, -1.0)
        return f"n{k:<4} won {int((y[m] > 0).sum()):<3} · night-before {rn.mean():+6.1%} · BSP {rb.mean():+6.1%} {rb.sum():+5.0f}pt"

    def yrs(m):
        return " | ".join(f"{yr} {stat(m & (days >= f'{yr}-01') & (days < f'{yr + 1}-01'))}" for yr in (2025, 2026))
    rest = bot & ~core
    groups = (("CORE all", bot & core),
              ("CORE 7lb+ below last win", bot & core & (mark == "7+ below")),
              ("CORE 1-6lb below", bot & core & (mark == "1-6 below")),
              ("CORE on mark to +3lb", bot & core & (mark == "-0/+3")),
              ("CORE TIGHT (within 6lb)", bot & core & (mark != "7+ below")),
              ("NOT core, random sample", rest & samp if samp is not None else rest),
              ("NOT core, all", rest))
    out = ["", "HARRY'S CORE ANGLE by distance below the last winning mark - full bot bets (30/1 cap):"]
    for lab, m in groups:
        out.append(f"  {lab:26} {stat(m)}")
        out.append(f"  {'':26}   by year: {yrs(m)}")
    return out


def _bot_filters(db, d, ii, y, fs, pb, bs, p1, p10, days, bot, samp=None) -> list[str]:
    """Every bet the NEW bot makes (value pick, 30/1 cap, no late skip) split every useful way, 2025 vs 2026.
    A filter is only worth having if the group loses in BOTH years - one bad year is noise."""
    n = len(ii)
    cb = np.array(d.cband, dtype=object)[ii] if d.cband else np.array(["?"] * n, dtype=object)
    field = np.array(d.field)[ii] if len(d.field) else np.zeros(n)
    sty = np.array(["?"] * n, dtype=object)
    try:
        st = {(r, h): s_ for r, h, s_ in db.execute("SELECT race_id, horse_id, style FROM pstyle")}
        for j, i in enumerate(ii):
            sty[j] = st.get((d.rid[i], d.horse[i])) or "?"
    except Exception:  # noqa: BLE001
        pass
    gap = pb * fs
    y25, y26 = (days >= "2025-03") & (days < "2026-01"), days >= "2026-01"
    late = (p10 > 1) & (p1 * 1.10 <= p10)
    drift = (p10 > 1) & (p1 >= p10 * 1.10)

    def cell(m):
        k = int(m.sum())
        if k < 15:
            return f"n{k:<4} {'':>7}", None
        r = np.where(y[m] > 0, (bs[m] - 1) * 0.98, -1.0)
        return f"n{k:<4} {r.mean():+6.0%}", r.mean()
    groups = [("CLASS " + c, cb == c) for c in sorted(set(cb[bot]), key=str)]
    groups += [("OPENED 4/1-7/1", fs < 8), ("OPENED 7/1-11/1", (fs >= 8) & (fs < 12)), ("OPENED 11/1-19/1", fs >= 12),
               ("1-MIN under 6/1", p1 < 7), ("1-MIN 6/1-12/1", (p1 >= 7) & (p1 < 13)), ("1-MIN 12/1-20/1", (p1 >= 13) & (p1 < 21)),
               ("1-MIN 20/1-30/1", p1 >= 21),
               ("EDGE 10-15%", gap < 1.15), ("EDGE 15-20%", (gap >= 1.15) & (gap < 1.20)), ("EDGE 20-30%", (gap >= 1.20) & (gap < 1.30)),
               ("EDGE 30%+", gap >= 1.30),
               ("FIELD under 8", field < 8), ("FIELD 8-11", (field >= 8) & (field < 12)), ("FIELD 12-15", (field >= 12) & (field < 16)),
               ("FIELD 16+", field >= 16),
               ("LAST 10 MIN backed 10%+", late), ("LAST 10 MIN drifted 10%+", drift), ("LAST 10 MIN steady", ~late & ~drift)]
    groups += [(f"STYLE {k}", sty == k) for k in ("F", "P", "M", "H")]
    out = _per_race_section(d, ii, y, bs, gap, days, bot, samp)
    out += ["", "BOT FILTER HUNT - every bet the NEW bot makes (no late skip, 30/1 cap), ROI at BSP. "
           "Cut a group only if it loses in BOTH 2025 and 2026 (✂️). One bad year = noise:",
           f"    {'group':28} {'all':>12}   {'2025':>12}   {'2026':>12}" + ("   random sample" if samp is not None else "")]
    for lab, g in groups:
        m = bot & g
        if m.sum() < 15:
            continue
        a, _ = cell(m)
        c5, r5 = cell(m & y25)
        c6, r6 = cell(m & y26)
        flag = " ✂️" if (r5 is not None and r6 is not None and r5 < 0 and r6 < 0) else (
            " ⭐" if (r5 is not None and r6 is not None and r5 > 0.15 and r6 > 0.15) else "")
        extra = f"   {cell(m & samp)[0]}" if samp is not None else ""
        out.append(f"    {lab:28} {a}   {c5}   {c6}{extra}{flag}")
    return out


def _ranking_section(d, ii, fs, pb, bsp, y, pick, samp) -> list[str]:
    """Does ranking the day's list pick better bets? Each day's live-rule picks are ranked by a score and split
    into the top / middle / bottom third OF THAT DAY, then ROI at the night-before bookie price and at BSP."""
    n = len(ii)
    cb = np.array(d.cband, dtype=object)[ii] if d.cband else np.array(["?"] * n, dtype=object)
    days = np.array([d.key[i][0] for i in ii], dtype=object)
    gap = pb * fs
    band = np.where((fs >= 8) & (fs <= 12), 1.15, np.where(fs < 7, 0.85, 1.0))
    irl = np.array([str(c).startswith("Ireland") for c in cb])
    top_grade = np.array([str(c).startswith(("Class 1", "Class 3")) for c in cb])
    scores = (("EDGE only (biggest edge first)", gap),
              ("PRICE BAND only (7/1-11/1 first)", band + gap * 1e-3),
              ("CLAUDE'S METHOD (edge x price band x Ireland x not Class 1-3)",
               gap * band * np.where(irl, 1.10, 1.0) * np.where(top_grade, 0.90, 1.0)),
              ("RANDOM order (the baseline)", np.random.default_rng(7).random(n)))
    out = ["", "RANKING THE DAY'S LIST - each day's live-rule picks ranked, split into that day's top / middle / "
           "bottom third (days with 3+ picks). ROI at the night-before bookie price · at BSP (exam):"]

    def roi(m, px):
        return np.where(y[m] > 0, px[m] - 1, -1.0).mean() if m.sum() else 0.0

    for lab, sc in scores:
        third = np.full(n, -1)
        for day in np.unique(days[pick]):
            idx = np.flatnonzero(pick & (days == day))
            if len(idx) < 3:
                continue
            order = idx[np.argsort(-sc[idx], kind="stable")]
            k = len(order)
            for pos, j in enumerate(order):
                third[j] = min(2, pos * 3 // k)
        out.append(f"  {lab}:")
        for t, name in ((0, "top third"), (1, "middle third"), (2, "bottom third")):
            m = third == t
            mb = m & (bsp > 1)
            rb = np.where(y[mb] > 0, (bsp[mb] - 1) * 0.98, -1.0).mean() if mb.sum() else 0.0
            extra = ""
            if samp is not None and (m & samp).sum() >= 15:
                extra = f" · random sample n{int((m & samp).sum())} night-before {roi(m & samp, fs):+.0%}"
            out.append(f"    {name:13} n{int(m.sum()):<5} won {int(y[m].sum()):<4} · night-before {roi(m, fs):+6.1%}"
                       f" · at BSP {rb:+6.1%}{extra}")
    return out


def _moves_section(hist, d, ii, fs, y, exam, samp, pb, line) -> list[str]:
    """Value picks split by what the Betfair market did from 10 min before the off to BSP, and by running style.
    The move is only known at the off, so the 'bet at BSP' column is the one a late bot could actually get
    (roughly: it would back at ~1 min, which tracked BSP closely in the late-price test)."""
    from .factors import _bfnorm, _clean_course
    from .steamers import _num
    try:
        db = hist.db
        bf = {}
        for day, venue, name, p10, a10, bsp in db.execute(
                "SELECT day, venue, name, p10, a10, bsp FROM bfhist WHERE day >= ?", (BLEND_END,)):
            p10, bsp = _num(p10), _num(bsp)
            if p10 and bsp and p10 > 1 and bsp > 1 and _num(a10) is not None and a10 <= 10:
                bf[(day, _bfnorm(venue), _bfnorm(name))] = (p10, bsp)
        sty = {(r, h): s for r, h, s in db.execute("SELECT race_id, horse_id, style FROM pstyle")}
    except Exception as e:  # noqa: BLE001
        return ["", f"(market-move split skipped: {e})"]
    n = len(ii)
    mv = np.full(n, np.nan)
    bsp = np.zeros(n)
    st = np.array(["?"] * n, dtype=object)
    for j, i in enumerate(ii):
        day, course, horse = d.key[i]
        hit = bf.get((day, _bfnorm(_clean_course(course)), _bfnorm(horse)))
        if hit:
            mv[j] = hit[1] / hit[0] - 1  # negative = backed (BSP shorter than 10 min before)
            bsp[j] = hit[1]
        st[j] = sty.get((d.rid[i], d.horse[i])) or "?"
    has = ~np.isnan(mv)
    hc = np.array(["handicap" in c and "non-handicap" not in c for c in d.cband])[ii] if d.cband else np.ones(n, bool)
    value = exam & (pb * fs >= 1.10) & (fs <= 50) & has
    live = value & hc & (fs >= 5) & (fs <= 20)

    def roi_bsp(pick):
        if pick.sum() == 0:
            return ""
        r = np.where(y[pick] > 0, (bsp[pick] - 1) * 0.98, -1.0).mean()
        return f" · ROI at BSP {r:+.1%}"
    groups = (("backed 20%+", mv <= -0.20 / 1.20), ("backed 10%+", mv <= -0.10 / 1.10),
              ("backed 0-10%", (mv < 0) & (mv > -0.10 / 1.10)), ("steady/drifted", mv >= 0))
    out = ["", f"VALUE PICKS × WHAT THE MARKET DID FROM 10 MIN BEFORE THE OFF TO BSP (exam, {int(has[exam].sum()):,} "
           "runs matched to Betfair). 'backed 10%+' = BSP at least 10% shorter than the 10-min price.",
           "  ROI = at the bookie price taken the night before · ROI at BSP = what a late bot would roughly get"]
    for lab, base in (("all value picks (10%+)", value), ("THE LIVE RULE (hcap 4/1-19/1)", live)):
        out.append(f"  {lab}:")
        out.append(f"    {'everything':15} " + line(base, exam) + roi_bsp(base))
        for g, m in groups:
            pick = base & m
            if pick.sum() >= 15:
                out.append(f"    {g:15} " + line(pick, exam) + roi_bsp(pick))
    out += _still_value(fs, pb, bsp, mv, y, exam, has, hc, line)
    out += _who_gets_backed(d, ii, fs, pb, bsp, mv, y, exam, has, hc)
    out += _who_gets_backed(d, ii, fs, pb, bsp, mv, y, exam, has, hc, drift=True)
    out += _ranking_section(d, ii, fs, pb, bsp, y, live & has, samp)
    out += _late_rule(db, d, ii, y, exam, value, live, line, fs)
    out.append("  by running style (all value picks) - F front · P prominent · M mid · H held up:")
    for s_ in ("F", "P", "M", "H"):
        for g, m in (("all", np.ones(n, bool)), ("backed 10%+", mv <= -0.10 / 1.10), ("not backed", mv > -0.10 / 1.10)):
            pick = value & (st == s_) & m
            if pick.sum() >= 15:
                out.append(f"    {s_} {g:12} " + line(pick, exam) + roi_bsp(pick))
    return out


# ------------------------------------------------------------------ live model
MODEL_FILE = "value_model.json"


def fit_live(hist, path, min_count: int = 200, codes: str = "HCB") -> str:
    """Model for the daily value list. Blend coefficients come from form odds fitted BEFORE Mar 2025 (so they
    are judged out of sample, as in the exam); the form odds used live are then refitted on ALL races."""
    t0 = time.time()
    d = collect(hist, codes)
    flat, offs, _per, price, won, race = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)
    n_all = len(price)
    fit_end = int(FIT_END.replace("-", ""))
    order = np.lexsort((np.arange(n_all), race))
    race_o = race[order]
    starts = np.flatnonzero(np.r_[True, race_o[1:] != race_o[:-1]])
    good_race = np.add.reduceat(won[order], starts) == 1
    run_of = np.repeat(np.arange(n_all), np.diff(offs))
    cnt = np.bincount(flat[(day < fit_end)[run_of]], minlength=len(d.names))
    keep = np.array([i for i in np.where(cnt >= min_count)[0] if not d.names[i].startswith("price =")], dtype=int)
    keep_cols = np.full(len(d.names), -1)
    keep_cols[keep] = np.arange(len(keep))
    T = len(keep)
    sizes = np.diff(np.append(starts, n_all))
    race_day = day[order[starts]]

    def subset(mask_race):
        sel_r = np.where(mask_race)[0]
        idx = np.concatenate([order[starts[r]:starts[r] + sizes[r]] for r in sel_r]) if len(sel_r) else np.array([], int)
        rs = np.cumsum(np.r_[0, sizes[sel_r][:-1]]) if len(sel_r) else np.array([], int)
        return idx, rs

    def form(mask_race):
        idx, rs = subset(mask_race)
        r, c = _design(d, idx, keep_cols, flat, offs)
        return fit_form(r, c, len(idx), T, won[idx], rs)

    w_old = form(good_race & (race_day < fit_end))
    te_idx, te_rs = subset(race_day >= fit_end)
    r2, c2 = _design(d, te_idx, keep_cols, flat, offs)
    p_form = np.zeros(n_all)
    p_form[te_idx] = _softmax_by_race(_scores(r2, c2, len(te_idx), w_old), te_rs)
    bk = bookie_prices(hist)
    m = [(i, bk[(d.rid[i], d.horse[i])][0]) for i in te_idx if (d.rid[i], d.horse[i]) in bk]
    if len(m) < 500:
        return f"Only {len(m)} priced runs since {FIT_END} - not enough to fit the blend."
    ii = np.array([a for a, _ in m])
    fs = np.array([b for _, b in m])
    wb = _logistic(np.column_stack([_logit(1 / fs), _logit(p_form[ii])]), won[ii])
    w_all = form(good_race)
    json.dump({"fitted": time.strftime("%Y-%m-%d"), "tokens": [d.names[k] for k in keep],
               "w": [float(x) for x in w_all], "blend": [float(x) for x in wb], "runs": int(n_all),
               "blend_runs": len(m)}, open(path, "w"))
    try:  # keep each week's fit so a replay can use the model a past list was really made with
        import shutil
        shutil.copy(path, str(path).replace(".json", f"_{time.strftime('%Y-%m-%d')}.json"))
    except OSError:
        pass
    return (f"{'FLAT ' if codes == 'F' else ''}Value model saved: {T} factors from {n_all:,} runs · blend on {len(m):,} priced runs "
            f"(weight on form odds {wb[2]:.2f}) · {time.time() - t0:.0f}s")


# ------------------------------------------------------------------ walk-forward on Betfair prices, 2020-2026
SNAP = {"60": ("p60", "a60", "60 min before"), "10am": ("p10am", "a10am", "10am"), "30": ("p30", "a30", "30 min before")}


def walk(hist, at: str = "60", min_count: int = 200, first_test: int = 2020, min_train_races: int = 5000) -> str:
    """Year by year: form odds trained on everything before last year, blend fitted on last year at the Betfair
    exchange price `at` (60 min before the off by default, only if it traded in the last 30 min), then bets in
    THIS year the model never saw - backed at that exchange price and, separately, at BSP (2% commission)."""
    from .factors import _bfnorm, _clean_course

    t0 = time.time()
    col, age_col, label = SNAP[at]
    d = collect(hist)
    flat, offs, _per, price, won, race = d.arrays()
    day = np.frombuffer(d.day, dtype=np.uint32)
    year = (day // 10000).astype(int)
    n_all = len(price)
    # Betfair snapshot price for each runner
    snap = {}
    for dd, venue, name, p, a, b in hist.db.execute(f"SELECT day, venue, name, {col}, {age_col}, bsp FROM bfhist"):
        if isinstance(p, (int, float)) and p > 1 and isinstance(a, (int, float)) and a <= 30:
            snap[(dd, _bfnorm(venue), _bfnorm(name))] = (p, b if isinstance(b, (int, float)) and b > 1 else None)
    px = np.zeros(n_all)
    bsp = np.zeros(n_all)
    for i, (dd, course, horse) in enumerate(d.key):
        hit = snap.get((dd, _bfnorm(_clean_course(course)), _bfnorm(horse)))
        if hit:
            px[i] = hit[0]
            bsp[i] = hit[1] or 0.0
    order = np.lexsort((np.arange(n_all), race))
    race_o = race[order]
    starts = np.flatnonzero(np.r_[True, race_o[1:] != race_o[:-1]])
    sizes = np.diff(np.append(starts, n_all))
    good_race = np.add.reduceat(won[order], starts) == 1
    race_year = year[order[starts]]
    run_of = np.repeat(np.arange(n_all), np.diff(offs))

    def subset(mask_race):
        sel_r = np.where(mask_race)[0]
        idx = np.concatenate([order[starts[r]:starts[r] + sizes[r]] for r in sel_r]) if len(sel_r) else np.array([], int)
        rs = np.cumsum(np.r_[0, sizes[sel_r][:-1]]) if len(sel_r) else np.array([], int)
        return idx, rs

    bands = np.searchsorted(np.array([3.0, 5.0, 10.0, 20.0, 50.0]), np.where(bsp > 1, bsp, price), side="right")
    out = [f"OUR ODDS vs BETFAIR, YEAR BY YEAR · decision price = exchange {label} (traded within 30 min) · "
           f"bets settled at that price and at BSP, 2% commission",
           f"Each year: form odds trained on all years before LAST year, blend fitted on last year, bets on THIS year "
           f"(never seen). Matched to Betfair: {int((px > 1).sum()):,} of {n_all:,} runs.", "",
           "year · runners priced · accuracy ours vs market vs BSP (lower better) · VALUE BETS 10%+ gap at 4/1-19/1: "
           "n · won · ROI at the price · ROI at BSP · vs same price"]
    tot = {"n": 0, "w": 0, "rp": 0.0, "rb": 0.0, "nb": 0, "aw": 0.0, "ae": 0.0}
    by_class: dict = {}
    for T in range(first_test, int(year.max()) + 1):
        tr_mask = good_race & (race_year < T - 1)
        if tr_mask.sum() < min_train_races:
            continue
        cnt = np.bincount(flat[(year < T - 1)[run_of]], minlength=len(d.names))
        keep = np.array([i for i in np.where(cnt >= min_count)[0] if not d.names[i].startswith("price =")], dtype=int)
        keep_cols = np.full(len(d.names), -1)
        keep_cols[keep] = np.arange(len(keep))
        tr_idx, tr_rs = subset(tr_mask)
        r, c = _design(d, tr_idx, keep_cols, flat, offs)
        w = fit_form(r, c, len(tr_idx), len(keep), won[tr_idx], tr_rs)
        ev_idx, ev_rs = subset((race_year == T - 1) | (race_year == T))
        r2, c2 = _design(d, ev_idx, keep_cols, flat, offs)
        p_form = np.zeros(n_all)
        p_form[ev_idx] = _softmax_by_race(_scores(r2, c2, len(ev_idx), w), ev_rs)
        bl = (year == T - 1) & (px > 1) & (p_form > 0)
        te = (year == T) & (px > 1) & (p_form > 0)
        if bl.sum() < 500 or te.sum() < 500:
            continue
        Xb = np.column_stack([_logit(1 / px), _logit(np.maximum(p_form, 1e-6))])
        wm = _logistic(Xb[bl][:, :1], won[bl])
        wb = _logistic(Xb[bl], won[bl])
        pm, pb = _pred(wm, Xb[:, :1]), _pred(wb, Xb)
        ll = (_ll(pb[te], won[te]), _ll(pm[te], won[te]))
        has_b = te & (bsp > 1)
        ll_b = _ll(np.clip(1 / bsp[has_b], 1e-4, .98), won[has_b]) if has_b.sum() else float("nan")
        pick = te & (pb * px >= 1.10) & (px >= 5) & (px <= 20)
        k = int(pick.sum())
        if k == 0:
            out.append(f"{T} · {int(te.sum()):,} · {ll[0]:.4f} vs {ll[1]:.4f} vs {ll_b:.4f} · no bets")
            continue
        rp = np.where(won[pick] > 0, (px[pick] - 1) * 0.98, -1.0)
        pb_mask = pick & (bsp > 1)
        rb = np.where(won[pb_mask] > 0, (bsp[pb_mask] - 1) * 0.98, -1.0)
        # same-price expectation from all of this year's runners at BSP
        e = np.where(bsp > 1, 1 / np.where(bsp > 1, bsp, 1), 0)
        rate = np.ones(6)
        for b in range(6):
            m = te & (bsp > 1) & (bands == b)
            if m.sum() and e[m].sum():
                rate[b] = won[m].sum() / e[m].sum()
        adj = (e[pb_mask] * rate[bands[pb_mask]]).sum()
        out.append(f"{T} · {int(te.sum()):,} · {ll[0]:.4f} vs {ll[1]:.4f} vs {ll_b:.4f} · n{k} won {int(won[pick].sum())}"
                   f" · ROI {rp.mean():+.1%} · at BSP {rb.mean() if len(rb) else 0:+.1%}"
                   f" · vs same price {won[pb_mask].sum() / max(adj, 1e-9):.2f}")
        for i, ret in zip(np.where(pick)[0], rp):
            lab = d.cband[i] if i < len(d.cband) else "?"
            g = by_class.setdefault(lab, [0, 0, 0.0])
            g[0] += 1
            g[1] += int(won[i] > 0)
            g[2] += ret
        tot["n"] += k
        tot["w"] += int(won[pick].sum())
        tot["rp"] += rp.sum()
        tot["rb"] += rb.sum()
        tot["nb"] += len(rb)
        tot["aw"] += won[pb_mask].sum()
        tot["ae"] += adj
    if tot["n"]:
        out += ["", f"ALL YEARS: {tot['n']:,} bets · {tot['w']} won · ROI at the price {tot['rp'] / tot['n']:+.1%} · "
                    f"at BSP {tot['rb'] / max(tot['nb'], 1):+.1%} · vs same price {tot['aw'] / max(tot['ae'], 1e-9):.2f}",
                "ALL YEARS by class (ROI at the price):"]
        for lab, (n, wn, r) in sorted(by_class.items(), key=lambda kv: -kv[1][0]):
            if n >= 30:
                out.append(f"  {lab:28} n{n:<5} won {wn:<4} ROI {r / n:+.1%}")
    out.append(f"\n({time.time() - t0:.0f}s)")
    return "\n".join(out)
