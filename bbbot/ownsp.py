"""Harry 23 Dec: 'the model should price everything before looking at a bookie price, then back anything bigger'.

Our own Betfair SP from FORM ONLY - no price of any kind for today's race goes in. It learns how the market ends up pricing
horses (Betfair SP, 2016-2023), is levelled on 2024 (so that 7.0 means 7.0), and is tried on 17 March - December 2025, which it
has never seen, against the bookies' 6pm night-before prices. GB handicap hurdles and chases. 2026 locked.

What goes in: everything in the factor table (form, trip, ground, track type, class, fitness, mark, weight) plus the horse's
Racing Post ratings against its mark, its SPs in EARLIER races, trainer and jockey win rates to date, and a change of jockey -
each also against the average of the other runners. Today's ground is the official one on the day, a small head start.

JUDGED, written down before running: best bookie price 25%+ bigger than ours, 20/1 or shorter. 100+ bets on each half of the
tracks, and worth over 0 against SP by more than the give or take on both."""
from __future__ import annotations

import hashlib
import math
import sqlite3
from collections import Counter, deque
from itertools import chain

import numpy as np

from . import bspguess, steam
from .bspguess import MAXP, MIN_N, value
from .factors import code
from .market2h import give_take

EDGE = 1.25
BASE = ["going5", "cls", "dist", "field", "pos1", "pos2", "pos3", "dnf3", "lto_won", "last_ranwell", "last_topweight", "last_excused",
        "last_firstback", "hot_w", "hot_n", "days_off", "fresh_runs", "fresh_pl", "n_jumps", "n_hcap", "n_code", "shp_runs", "shp_w", "shp_pl",
        "shp_rw", "grp_runs", "grp_w", "grp_pl", "grp_rw", "go_runs", "go_w", "go_pl", "trip_runs", "trip_w", "trip_pl", "trip_chg", "go_chg",
        "cls_chg", "age", "wt", "rating", "rating_chg2", "sire_sr"]
MORE = ["last SP", "SP before that", "shortest of last 3 SPs", "last RPR v mark", "best of last 3 RPRs v mark", "best of last 6 RPRs v mark",
        "trainer win rate", "jockey win rate", "jockey change", "claim", "beaten last time", "average beaten, last 3"]
RACE_LEVEL = {"going5", "cls", "dist", "field"}  # the same for every runner: no use against the race average
OWN = [c for c in BASE + MORE if c not in RACE_LEVEL]


class Rate:
    """Win rate to date with a memory of about 500 rides, pulled towards 10% when there's little to go on."""
    __slots__ = ("n", "w")

    def __init__(self):
        self.n = self.w = 0.0

    def get(self) -> float:
        return (self.w + 3.0) / (self.n + 30.0)

    def add(self, won: bool):
        self.n, self.w = self.n * 0.998 + 1, self.w * 0.998 + won


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else math.nan
    except (TypeError, ValueError):
        return math.nan


def table(hist_path: str, base, first: str = "2016-01-01", last: str = "2026-01-01", feats=None, extra=(), extra_gb=(),
          hcap: int = 1, region: str = "GB") -> dict:
    """One row per GB handicap runner over jumps (hcap=0: non-handicaps, hunter chases left out). Everything is read BEFORE the race updates it. For races still to come: feats =
    their own factor table, extra = their runners (columns as in the last query), extra_gb = their race_ids."""
    con = sqlite3.connect(f"file:{feats or base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    db = sqlite3.connect(hist_path, timeout=60)
    gb = {r for r, in db.execute("SELECT race_id FROM races2 WHERE region=? AND date >= ? AND date < ?"
                                   + ("" if hcap else bspguess.NO_HUNTERS), (region, first, last))} | set(extra_gb)
    q = f"FROM features WHERE hcap={int(hcap)} AND code IN ('H','C') AND date >= ? AND date < ?"
    n = con.execute(f"SELECT COUNT(*) {q}", (first, last)).fetchone()[0]
    X = np.full((n, len(BASE) + 1 + len(MORE)), np.nan, np.float32)
    race, horse, year, bsp, course, at, k = [], [], np.zeros(n, np.int16), np.zeros(n), [], {}, 0
    for row in con.execute(f"SELECT race_id, horse_id, date, course, bsp, code, {', '.join(BASE)} {q}", (first, last)):
        if row[0] not in gb:
            continue
        X[k, :len(BASE)] = [_f(v) for v in row[6:]]
        X[k, len(BASE)] = row[5] == "H"
        race.append(row[0])
        horse.append(row[1])
        course.append(str(row[3]))
        year[k], bsp[k] = int(str(row[2])[:4]), row[4] or 0
        at[(row[0], row[1])] = k
        k += 1
    con.close()
    print(f"  {k} runners to price; reading every race since 2014 in order", flush=True)
    seen, tr, jk = {}, {}, {}
    m = len(BASE) + 1
    batch, cur = [], None

    def flush(rs):
        for x in rs:  # look first ...
            i = at.get((x[0], x[1]))
            if i is None:
                continue
            h = seen.get(x[1], ())
            sp, rp, bt = [a[0] for a in h if a[0] == a[0]], [a[1] for a in h if a[1] == a[1]], [a[2] for a in h]
            mark = _f(x[9])
            j = jk[x[4]].get() if x[4] in jk else 0.1
            X[i, m:] = [math.log(sp[0]) if sp else np.nan, math.log(sp[1]) if len(sp) > 1 else np.nan,
                        math.log(min(sp[:3])) if sp else np.nan, rp[0] - mark if rp else np.nan, max(rp[:3]) - mark if rp else np.nan,
                        max(rp) - mark if rp else np.nan, tr[x[3]].get() if x[3] in tr else 0.1, j,
                        (j - jk[h[0][3]].get()) if h and h[0][3] in jk else 0.0, _f(x[10]), bt[0] if bt else np.nan,
                        sum(bt[:3]) / len(bt[:3]) if bt else np.nan]
        for x in rs:  # ... then learn from it
            won = x[5] == 1 and not x[6]
            for d_, key in ((tr, x[3]), (jk, x[4])):
                if key:
                    d_.setdefault(key, Rate()).add(won)
            if code(str(x[2] or "")) in ("H", "C"):
                b = 60.0 if x[6] or x[5] is None else 0.0 if won else min(_f(x[8]) if x[8] is not None else 30.0, 60.0)
                s, r = _f(x[7]), _f(x[11])
                seen.setdefault(x[1], deque(maxlen=6)).appendleft((s if s > 1 else math.nan, r if r > 0 else math.nan, b, x[4]))
    for x in chain(db.execute("SELECT ra.race_id, ru.horse_id, ra.type, ru.trainer_id, ru.jockey_id, ru.pos, ru.nf, ru.sp, ru.ovr, ru.rating, ru.claim,"
                        " ru.rpr FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date < ? AND ru.horse_id IS NOT NULL"
                        " ORDER BY ra.date, ra.off, ra.race_id", (last,)), extra):
        if x[0] != cur:
            flush(batch)
            cur, batch = x[0], []
        batch.append(x)
    flush(batch)
    db.close()
    ids = np.unique(np.array(race, object).astype(str), return_inverse=True)[1]
    return dict(X=X[:k], race=np.array(race, object), horse=np.array(horse, object), year=year[:k], bsp=bsp[:k], course=np.array(course, object), ids=ids)


def against_race(X: np.ndarray, ids: np.ndarray, cols: list | None = None) -> np.ndarray:
    """Add each horse's figures (cols: which ones) against the average of its race."""
    cols = cols if cols is not None else [k for k, c in enumerate(BASE + ["hurdle"] + MORE) if c in OWN]
    out = np.empty((len(X), len(cols)), np.float32)
    for a, k in enumerate(cols):
        x = X[:, k].astype(float)
        ok = ~np.isnan(x)
        s, c = np.bincount(ids, np.where(ok, x, 0)), np.bincount(ids, ok)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:, a] = x - (s / c)[ids]
    return np.hstack([X, out])


def whole(d: dict) -> np.ndarray:
    """Runners of races where every horse has a Betfair SP (GB fields run from 2 up)."""
    bad = np.bincount(d["ids"], d["bsp"] <= 1) > 0
    return ~bad[d["ids"]] & (np.bincount(d["ids"])[d["ids"]] > 1)


def share(s: np.ndarray, ids: np.ndarray) -> np.ndarray:
    e = np.exp(np.clip(s, -8, 8))
    return e / np.bincount(ids, e)[ids]


def fit(d: dict, rounds: int = 500, extra: tuple = (), last_too: bool = False) -> dict:
    """Learn on 2016-23, level on 2024. The result is plain text and numbers, so it can be saved. extra = names of figures added on the end of X.
    last_too: once it's levelled, learn again with the levelling year in as well (reteach.py; never the live model)."""
    import lightgbm as lgb
    X, ids, ok = against_race(d["X"], d["ids"]), d["ids"], whole(d)
    q = np.where(d["bsp"] > 1, 1 / np.maximum(d["bsp"], 1.01), np.nan)
    lq = np.log(q)
    y = lq - (np.bincount(ids, np.nan_to_num(lq)) / np.bincount(ids))[ids]
    tr = ok & (d["year"] <= 2023)
    names = BASE + ["hurdle"] + MORE + list(extra) + [f"{c} v the race" for c in OWN]

    def learnt(on):
        ds = lgb.Dataset(X[on], label=np.clip(y[on], -4, 4), params={"max_bin": 127, "verbose": -1})
        return lgb.train({"objective": "l2", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 100, "feature_fraction": 0.6,
                          "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 5, "num_threads": 1, "verbose": -1, "seed": 7}, ds, rounds)
    m = learnt(tr)
    p = share(m.predict(X), ids)
    lv = ok & (d["year"] == 2024)
    lo, hi = np.quantile(np.log(p[lv]), [0.01, 0.99])
    lp = np.clip(np.log(p[lv]), lo, hi)
    A = np.column_stack([np.ones(lv.sum()), lp, lp ** 2])
    c = np.linalg.lstsq(A, 1 / d["bsp"][lv] / p[lv], rcond=None)[0]   # how far real SP chances sit from ours, by price
    if last_too:
        m = learnt(tr | lv)
    gain = m.feature_importance("gain")
    return dict(trees=m.model_to_string(), c=[float(v) for v in c], lo=float(lo), hi=float(hi), top=[names[k] for k in np.argsort(-gain)[:10]])


def apply(model: dict, d: dict) -> np.ndarray:
    """Our SP for every runner in d. Whole races only: each horse is priced against the others."""
    import lightgbm as lgb
    p = share(lgb.Booster(model_str=model["trees"]).predict(against_race(d["X"], d["ids"])), d["ids"])
    lp, c = np.clip(np.log(p), model["lo"], model["hi"]), model["c"]
    return 1 / np.clip(p * np.clip(c[0] + c[1] * lp + c[2] * lp ** 2, 0.4, 2.5), 0.001, 0.95)


def price_all(d: dict, rounds: int = 500) -> tuple[np.ndarray, list]:
    m = fit(d, rounds)
    return apply(m, d), m["top"]


def report(b: dict, sp: np.ndarray, why: dict, top: list, what: str = "GB handicap hurdles and chases",
           bands: tuple = ((1, 5), (5, 8), (8, 12), (12, 18), (18, 30))) -> str:
    """b = night-before prices (bspguess.build), sp = our own price for the same horses (nan = not priced)."""
    keep = ~np.isnan(sp)
    now = [x for x, k in zip(b["now"], keep) if k]
    b, sp = {k: v[keep] for k, v in b.items() if k != "now"}, sp[keep]
    n = len(sp)
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in b["course"]], bool)
    if n < 500 or min(held.sum(), (~held).sum()) < 200:
        return f"Only {n} horses to compare - not enough. Left out: {why}"
    bsp, best, fair, race = b["bsp"], b["best"], b["fair"], b["race"]

    def half(x, q):
        return f"{x[q].mean():+.1%} (give or take {give_take(x[q], race[q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"

    def row(lab, m):
        x = value(best, bsp)
        s = f"  {lab}\n     worth: test {half(x, m & ~held)} · held-back {half(x, m & held)}"
        if m.any():
            s += (f"\n     went off shorter than you took {(bsp[m] < best[m]).mean():.0%} · middle: took {np.median(best[m]):.1f}, ours {np.median(sp[m]):.1f}, SP "
                  f"{np.median(bsp[m]):.1f} · {int(b['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected · actual profit "
                  f"{np.where(b['won'][m], best[m] - 1, -1).mean():+.1%}")
        return s
    small = fair <= MAXP

    def off(p):
        return f"typically {np.exp(np.median(np.abs(np.log(p[small] / bsp[small])))) - 1:.0%} out"
    x, y = np.log(sp / fair), np.log(bsp / fair)

    def pull(q):
        return float(np.cov(x[q], y[q])[0, 1] / np.var(x[q], ddof=1))
    out = ["OUR OWN PRICE FOR EVERY HORSE, MADE BEFORE LOOKING AT A BOOKIE - " + what + " · learnt from form and Betfair SP "
           "2016-23, levelled on 2024, tried on 2025 against 6pm night-before bookie prices · 'worth' = the bookie price against Betfair SP (over 0 = a good bet)",
           f"  {n} horses in {len(set(race))} races · left out: " + (", ".join(f"{k} {v} races" for k, v in why.items()) or "none"),
           "\n1. HOW CLOSE TO THE REAL SP? (20/1 or shorter)", f"  OUR PRICE, from form alone: {off(sp)}",
           f"  the bookies the night before, margin taken out: {off(fair)}", "  is ours level? when we say ... the real SP averages:"]
    for lo, hi in bands:
        m = (sp >= lo) & (sp < hi)
        if m.sum() >= 30:
            out.append(f"     {lo:.1f} to {hi:.1f}: we say {1 / np.mean(1 / sp[m]):.1f}, it was {1 / np.mean(1 / bsp[m]):.1f} (n{int(m.sum())})")
    out.append("  WHEN WE DISAGREE WITH THE BOOKIES, how far does SP move from their price towards ours? (0% = ignore us, 100% = we were right) "
               f"test {pull(~held):.0%} · held-back {pull(held):.0%}")
    ok, gap = best <= MAXP, best / sp
    J = ok & (gap >= EDGE)
    out += ["\n2. BACKING AT THE BEST BOOKIE PRICE, 6pm the night before, 20/1 or shorter", row("EVERY HORSE", ok)]
    for lab, m in (("bookie SHORTER than our price", gap < 1), ("0-10% bigger", (gap >= 1) & (gap < 1.10)), ("10-25% bigger", (gap >= 1.10) & (gap < 1.25)),
                   ("25-50% bigger", (gap >= 1.25) & (gap < 1.50)), ("50%+ bigger", gap >= 1.50)):
        out.append(row(lab, m & ok))
    out.append(row("JUDGED: 25%+ bigger than our price", J))
    out.append("\n3. EACH BOOKIE ON ITS OWN - 25%+ bigger than our price, 20/1 or shorter (not judged)")
    tab = []
    for nm, c in Counter(k for z in now for k in z).items():
        p = np.array([z.get(nm, 0.0) for z in now])
        al = (p > 1) & (p <= MAXP)
        m = al & (p >= EDGE * sp)
        if c >= 200 and m.any():
            v = value(np.maximum(p, 1.01), bsp)
            tab.append((int(m.sum()), f"  {nm}: {int(m.sum())} bets · worth: test {half(v, m & ~held)} · held-back {half(v, m & held)} · every horse {v[al].mean():+.1%}"))
    out += [t for _n, t in sorted(tab, key=lambda z: -z[0])]
    out += ["\nWHAT OUR PRICE LEANS ON MOST: " + " · ".join(top), "\nJUDGED:"]
    a, c, v = J & ~held, J & held, value(best, bsp)
    if min(a.sum(), c.sum()) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({int(a.sum())} test, {int(c.sum())} held-back; needs {MIN_N} on each)")
    else:
        good = [v[q].mean() > give_take(v[q], race[q]) for q in (a, c)]
        out.append("  " + ("PASSED" if all(good) else "FAILED") + " · worth over 0 by more than the give or take: " + " · ".join(
            f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), good)))
    return "\n".join(out)


def opened(hist_path: str, key: str = "--ownsp") -> str:
    """Note that the locked year has been opened for this idea (once the answer is ready to print, so a crash doesn't use it up)."""
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("CREATE TABLE IF NOT EXISTS lock_opens (ts TEXT, test TEXT)")
    seen = db.execute("SELECT ts FROM lock_opens WHERE test=? ORDER BY ts LIMIT 1", (key,)).fetchone()
    db.execute("INSERT INTO lock_opens VALUES (datetime('now'), ?)", (key,))
    db.commit()
    db.close()
    return (f"*** FINAL CHECK ON 2026 - ALREADY OPENED on {seen[0][:16]}. This re-run DOES NOT COUNT. ***" if seen else
            "*** FINAL CHECK - 2026 ONLY, opened for the first time. Whatever it says stands. ***")


def run(hist_path: str, base) -> str:
    d = table(hist_path, base, last="2027-01-01" if steam.FINAL else "2026-01-01")
    print("  learning", flush=True)
    sp, top = price_all(d)
    ours = {(r, h): p for r, h, p in zip(d["race"], d["horse"], sp)}
    del d
    print("  our prices are made - now reading the bookies'", flush=True)
    b, why = bspguess.load(hist_path, base)
    txt = report(b, np.array([ours.get((r, h), np.nan) for r, h in zip(b["race"], b["horse"])]), why, top)
    if steam.FINAL:
        txt = opened(hist_path) + "\n" + txt.replace("tried on 2025 against", "FINAL CHECK on 2026 against")
    return txt
