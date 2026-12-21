"""Harry 21 Dec - the new racing model, step 2: OUR OWN ODDS, one model per track shape.

Reads the factor table (features.sqlite, step 1). For each track-shape group it fits a conditional-logit model
(the classic racing model: each runner gets a score, win chances = softmax of the scores within the race) that STARTS
from the 10am Betfair price and learns how much each factor should nudge it. Walk-forward: to price year Y it only
learns from the years before Y (from 2016). 2026 stays locked unless BB_FINAL=1 (then it trains on 2016-25 and prices
2026 only). numpy only (the server has no scipy).

Report per shape: does the model know more than the market (log-likelihood per race v the 10am price alone), the
value bets (our price at least 10% bigger chance than Betfair's, 20/1 or shorter) with ROI, a tick worse, CLV v Betfair
SP, test v held-back tracks, year by year - and the factors it leans on most.
"""
from __future__ import annotations

import hashlib
import sqlite3
import time

import numpy as np

from . import steam

GROUPS = {"sharp-flat": ("sharp-flat",), "sharp-undulating": ("sharp-undulating",),
          "galloping-flat": ("galloping-flat",), "galloping-undulating": ("galloping-undulating",),
          "stiff": ("stiff-flat", "stiff-undulating", "stiff-uphill", "stiff-very undulating")}

LOAD = ("race_id, date, course, shape, code, hcap, pos1, pos2, pos3, dnf3, lto_won, last_ranwell, last_topweight,"
        " last_excused, last_firstback, hot_w, hot_n, days_off, fresh, fresh_runs, fresh_pl, n_jumps, n_hcap, n_code,"
        " shp_runs, shp_w, shp_pl, shp_rw, grp_runs, grp_w, grp_pl, grp_rw, shpgo_runs, shpgo_pl, go_runs, go_w,"
        " go_pl, trip_runs, trip_w, trip_pl, trip_chg, go_chg, cls_chg, age, wt, rating, rating_chg2, sire_sr,"
        " p10am, bsp, won, field, p30")


def _rate(w, n, prior, k=3.0):
    return (w + prior * k) / (n + k)


def factors(c: dict) -> tuple[np.ndarray, list[str]]:
    """Numeric factors from the table columns. Missing values -> 0 plus a 'missing' flag where it matters."""
    f, names = [], []

    def add(name, v):
        names.append(name)
        f.append(np.nan_to_num(np.asarray(v, dtype=float)))
    p1, p2, p3 = (np.asarray(c[k], dtype=float) for k in ("pos1", "pos2", "pos3"))
    for k, p in (("1", p1), ("2", p2), ("3", p3)):
        add(f"placed run-{k}", (p <= 3) & ~np.isnan(p))
        add(f"DNF run-{k}", p == 99)
        add(f"unplaced run-{k}", (p > 3) & (p < 99))
    add("won last time", c["lto_won"])
    add("ran well last time", c["last_ranwell"])
    add("top weight last time", c["last_topweight"])
    add("last run excused (track type)", c["last_excused"])
    add("last run was first back", c["last_firstback"])
    hn = np.asarray(c["hot_n"], dtype=float)
    add("hot form (others won next time)", np.where(hn > 0, np.asarray(c["hot_w"], float) / np.maximum(hn, 1), 0))
    do = np.asarray(c["days_off"], dtype=float)
    add("days off (log)", np.log1p(np.nan_to_num(do)))
    add("debut over jumps", np.isnan(do))
    add("fresh today (60+ days)", c["fresh"])
    fr = np.asarray(c["fresh_runs"], float)
    add("record when fresh", np.where(fr > 0, _rate(np.asarray(c["fresh_pl"], float), fr, 0.3) - 0.3, 0))
    nj = np.asarray(c["n_jumps"], float)
    add("jumps runs (log)", np.log1p(nj))
    add("handicap runs (log)", np.log1p(np.asarray(c["n_hcap"], float)))
    nc = np.asarray(c["n_code"], float)
    add("unexposed in this code (3 or fewer)", nc <= 3)
    for pre, lab in (("shp", "exact shape"), ("grp", "track group")):
        n_ = np.asarray(c[f"{pre}_runs"], float)
        add(f"{lab}: runs (log)", np.log1p(n_))
        add(f"{lab}: win rate", _rate(np.asarray(c[f"{pre}_w"], float), n_, 0.12) - 0.12)
        add(f"{lab}: place rate", _rate(np.asarray(c[f"{pre}_pl"], float), n_, 0.35) - 0.35)
        add(f"{lab}: ran-well rate", _rate(np.asarray(c[f"{pre}_rw"], float), n_, 0.35) - 0.35)
    n_ = np.asarray(c["shpgo_runs"], float)
    add("shape + today's ground: place rate", _rate(np.asarray(c["shpgo_pl"], float), n_, 0.35) - 0.35)
    n_ = np.asarray(c["go_runs"], float)
    add("today's ground: win rate", _rate(np.asarray(c["go_w"], float), n_, 0.12) - 0.12)
    add("today's ground: place rate", _rate(np.asarray(c["go_pl"], float), n_, 0.35) - 0.35)
    n_ = np.asarray(c["trip_runs"], float)
    add("today's trip: win rate", _rate(np.asarray(c["trip_w"], float), n_, 0.12) - 0.12)
    add("today's trip: place rate", _rate(np.asarray(c["trip_pl"], float), n_, 0.35) - 0.35)
    for k, lab in (("trip_chg", "trip change (f)"), ("go_chg", "ground change (bands)"),
                   ("cls_chg", "class change (+ = drop)")):
        v = np.asarray(c[k], dtype=float)
        add(lab, np.clip(np.nan_to_num(v), -8, 8))
    ag = np.asarray(c["age"], float)
    add("age", ag)
    add("age squared", ag ** 2)
    add("weight (lb)", c["wt"])
    rt = np.asarray(c["rating"], float)
    add("official rating", rt)
    add("no rating", np.isnan(rt))
    add("rating change, 2 runs (lb)", np.clip(np.nan_to_num(np.asarray(c["rating_chg2"], float)), -20, 20))
    ss = np.asarray(c["sire_sr"], float)
    add("sire jumps win rate", np.where(np.isnan(ss), 0, ss - 0.12))
    add("sire unknown", np.isnan(ss))
    return np.vstack(f).T, names


def _fit(X, base, y, starts, lam=1.0, iters=400, lr=0.05):
    """Conditional logit, score = a*base + X.w, softmax within each race (races are contiguous; starts = first rows).
    Adam on the mean negative log-likelihood per race + L2 on w."""
    n, k = X.shape
    th = np.zeros(k + 1)
    th[0] = 1.0
    m_, v_ = np.zeros(k + 1), np.zeros(k + 1)
    Z = np.column_stack([base, X])
    nr = len(starts)
    sz = np.diff(np.append(starts, n))
    for t in range(1, iters + 1):
        s = Z @ th
        s -= np.repeat(np.maximum.reduceat(s, starts), sz)
        e = np.exp(s)
        p = e / np.repeat(np.add.reduceat(e, starts), sz)
        g = Z.T @ (p - y) / nr
        g[1:] += lam * th[1:] / nr
        m_ = 0.9 * m_ + 0.1 * g
        v_ = 0.999 * v_ + 0.001 * g * g
        th -= lr * (m_ / (1 - 0.9 ** t)) / (np.sqrt(v_ / (1 - 0.999 ** t)) + 1e-8)
    return th


def _probs(Z, th, starts, n):
    sz = np.diff(np.append(starts, n))
    s = Z @ th
    s -= np.repeat(np.maximum.reduceat(s, starts), sz)
    e = np.exp(s)
    return e / np.repeat(np.add.reduceat(e, starts), sz)


def run(path: str, only: str | None = None, margin: float = 0.10, maxp: float = 21.0) -> str:
    t0 = time.time()
    con = sqlite3.connect(path)
    # Harry 21 Dec: historic prices are Betfair LAST TRADED prices - stale and noisy at 10am. So the model decides on
    # the 30-min price (traded within 15 min, busy markets) and every bet is settled at Betfair SP (always backable).
    where = " WHERE p30 IS NOT NULL AND p30 > 1 AND bsp IS NOT NULL AND bsp > 1 AND shape != ''"
    n_all = con.execute("SELECT COUNT(*) FROM features" + where).fetchone()[0]
    cols = [x.strip() for x in LOAD.split(",")]
    STR = {"race_id", "date", "course", "shape", "code"}
    c = {k: (np.empty(n_all, dtype=object) if k in STR else np.full(n_all, np.nan, dtype=np.float32)) for k in cols}
    cur = con.execute(f"SELECT {LOAD} FROM features" + where + " ORDER BY race_id")
    at = 0
    while True:  # chunked into compact arrays - the server has 1GB
        chunk = cur.fetchmany(20000)
        if not chunk:
            break
        for j, k in enumerate(cols):
            v = [r[j] for r in chunk]
            if k in STR:
                c[k][at:at + len(chunk)] = v
            else:
                c[k][at:at + len(chunk)] = [np.nan if x is None else x for x in v]
        at += len(chunk)
    con.close()
    rid = c["race_id"]
    year = np.array([int(str(d)[:4]) for d in c["date"]])
    shape = c["shape"]
    course = c["course"]
    p10 = c["p30"].astype(float)   # the DECISION price: 30 min before the off
    bsp = np.nan_to_num(c["bsp"].astype(float))
    won = np.nan_to_num(c["won"].astype(float))
    field_ = c["field"].astype(float)
    X, names = factors(c)
    X = X.astype(np.float32)
    for k in list(c):
        if k not in ("race_id",):
            del c[k]
    held = np.array([int(hashlib.md5(str(x).encode()).hexdigest(), 16) % 2 == 0 for x in course])
    # keep only races where EVERY runner had a 30-min price and an SP (4+ runners). Never choose races by who won - the first
    # version kept races whose WINNER was priced, which made the priced horses look far better than they were.
    st = np.flatnonzero(np.r_[True, rid[1:] != rid[:-1]])
    sz = np.diff(np.append(st, len(rid)))
    fld = np.nan_to_num(field_[st])
    wsum = np.add.reduceat(won, st)
    okr = (sz >= 4) & (sz == fld) & (wsum == 1)
    keep = np.repeat(okr, sz)
    inv = 1 / p10
    q = inv / np.repeat(np.add.reduceat(inv, st), sz)  # the market's chances at 30 min, margin removed
    base = np.log(q)
    final = steam.FINAL
    test_years = [2026] if final else list(range(2018, 2026))
    out = [f"  races used: {int(okr.sum())} of {len(st)} (only races with a 30-min price and SP for EVERY runner)",
           ("FINAL CHECK - 2026 priced by models trained on 2016-25" if final else
            "DEVELOPMENT - walk-forward: each year priced by a model trained on the years before it (2026 locked)"),
           f"OUR OWN ODDS, ONE MODEL PER TRACK SHAPE - starts from the 30-min Betfair price, learns how much each "
           f"factor should move it · value bet = our chance at least {margin:.0%} above the market's 30-min chance "
           f"(margin removed), {maxp - 1:.0f}/1 or shorter at 30 min · SETTLED AT BETFAIR SP · ROI after 2% commission"]
    for g, shapes in GROUPS.items():
        if only and only != g:
            continue
        gm = keep & np.isin(shape, shapes)
        if gm.sum() < 5000:
            continue
        bets_all = []  # (year, price, won, bsp, held)
        bench, books = [], []
        ll_m = ll_o = 0.0
        nraces = 0
        coef = None
        for Y in test_years:
            tr = gm & (year < Y) & (year >= 2016)
            te = gm & (year == Y)
            if tr.sum() < 3000 or te.sum() < 200:
                continue
            Xi, bi, yi = X[tr], base[tr], won[tr]
            mu, sd = Xi.mean(0), Xi.std(0)
            sd[sd == 0] = 1
            ri = rid[tr]
            sti = np.flatnonzero(np.r_[True, ri[1:] != ri[:-1]])
            th = _fit((Xi - mu) / sd, bi, yi, sti)
            coef = th
            rt = rid[te]
            stt = np.flatnonzero(np.r_[True, rt[1:] != rt[:-1]])
            Zt = np.column_stack([base[te], (X[te] - mu) / sd])
            pm = _probs(Zt, th, stt, int(te.sum()))
            qt, yt = q[te], won[te]
            ll_m += float(np.log(np.clip(pm[yt == 1], 1e-9, 1)).sum())
            ll_o += float(np.log(np.clip(qt[yt == 1], 1e-9, 1)).sum())
            nraces += len(stt)
            pr = p10[te]
            sp_ = bsp[te]
            v = (pm >= qt * (1 + margin)) & (pr <= maxp)  # the MODEL disagrees with the market by 10%+
            for pp, ww, bb, hh in zip(sp_[v], yt[v], pr[v], held[te][v]):  # settled at Betfair SP
                bets_all.append((Y, pp, ww, bb, hh))
            for pp, ww in zip(sp_[pr <= maxp], yt[pr <= maxp]):  # benchmark: back EVERY runner at SP
                bench.append((pp, ww))
            bk = np.add.reduceat(1 / pr, stt)
            books.extend(bk.tolist())
        if not nraces:
            continue
        out.append(f"\n== {g.upper()} ({', '.join(shapes)}) ==")
        bm = np.array(bench, dtype=float)
        bpl = np.where(bm[:, 1] == 1, (bm[:, 0] - 1) * (1 - steam.COMM), -1.0)
        bka = np.array(books)
        out.append(f"  BENCHMARK - back EVERY runner at Betfair SP (20/1 or shorter at 30 min): n{len(bm)} ROI "
                   f"{bpl.mean():+.1%} · 30-min book % per race: median {np.median(bka):.0%}, under 100% in "
                   f"{(bka < 1).mean():.0%} of races")
        gain = (ll_m - ll_o) / nraces
        out.append(f"  knows more than the market? log-likelihood per race v the 30-min price alone: {gain:+.4f} "
                   f"({'model better' if gain > 0 else 'market better'}) over {nraces} races")
        if not bets_all:
            out.append("  no value bets")
            continue
        b = np.array([(y_, p_, w_, s_, h_) for y_, p_, w_, s_, h_ in bets_all], dtype=float)
        for lab, m in (("test tracks", b[:, 4] == 0), ("HELD-BACK tracks", b[:, 4] == 1)):
            bb = b[m]
            if len(bb) < 30:
                out.append(f"  {lab:18} n{len(bb)} (too few)")
                continue
            pl = np.where(bb[:, 2] == 1, (bb[:, 1] - 1) * (1 - steam.COMM), -1.0)
            pl1 = np.where(bb[:, 2] == 1, (steam.tick_down(bb[:, 1]) - 1) * (1 - steam.COMM), -1.0)
            okb = bb[:, 3] > 1   # col 3 = the 30-min price: did SP drift (+) or shorten (-) from it?
            clv = np.exp(np.log(bb[okb, 1] / bb[okb, 3]).mean()) - 1 if okb.sum() >= 20 else float("nan")
            yrs = sorted(set(bb[:, 0].astype(int)))
            by = " | ".join(f"{y_} {pl[bb[:, 0] == y_].mean():+.0%}" for y_ in yrs)
            out.append(f"  {lab:18} n{len(bb):<6} ROI {pl.mean():+.1%} · 1 tick worse {pl1.mean():+.1%} · winners "
                       f"{int(bb[:, 2].sum())} · SP v 30-min price {clv:+.1%} · winning years "
                       f"{sum(1 for y_ in yrs if pl[bb[:, 0] == y_].sum() > 0)}/{len(yrs)}\n      by year: {by}")
        if coef is not None:
            w = coef[1:]
            top = np.argsort(-np.abs(w))[:8]
            out.append(f"  market weight {coef[0]:.2f} (1.00 = trusts Betfair fully) · factors it leans on most "
                       "(+ = makes a horse MORE likely than its price says):")
            out.append("    " + " · ".join(f"{names[i]} {w[i]:+.2f}" for i in top))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(out)
