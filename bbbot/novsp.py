"""Harry 23 Dec: rule L's idea in the other jumps races - 'I meant jumps non handicap'.

Its OWN model: every GB novice, maiden, beginners', juvenile, conditions and graded race over hurdles and fences (hunter chases left
out: their form is in points, which we don't have). Same method as ownsp.py - priced from form alone before looking at a bookie,
learnt on Betfair SP 2016-23, levelled on 2024, tried on 17 March - December 2025 against 6pm night-before bookie prices.

These horses are lightly raced and many have no mark, so on top of rule L's figures go: Racing Post ratings as they stand (not against
a mark), bumper and flat form, the trainer's record in these races and with first-timers over jumps, and the type of race.

JUDGED, written down before running, the same bar as rule L: best bookie price 25%+ bigger than ours, 20/1 or shorter; 100+ bets on each
half of the tracks; worth over 0 against SP by more than the give or take on both. If it passes, BB_FINAL=1 opens 2026 once for it.

24 Dec: FAILED on 2025 (+5.7% / +11.9%), but horses that had already run over jumps were well over 0 on both halves. That was picked out after
seeing the results, so it counts for nothing until it has been tried on a year nobody has seen: --hasrun with BB_FINAL=1, ONCE, the rule fixed
beforehand - has run over jumps, best bookie price 25%+ bigger than ours, 20/1 or shorter, no breeding, same bar. If it fails, non-handicaps
are dropped for good."""
from __future__ import annotations

import hashlib
import math
import sqlite3
from collections import deque
from datetime import date

import numpy as np

from . import bspguess, ownsp, steam
from .bspguess import MAXP, value
from .factors import code
from .market2h import give_take
from .ownsp import BASE, EDGE, MORE, RACE_LEVEL, Rate, _f, against_race, share, whole

KINDS = ("novices'", "maiden", "beginners'", "mares'", "juvenile")
EXTRA = ["last RPR", "best of last 3 RPRs", "best of last 6 RPRs", "best RPR over today's obstacles", "jumps wins", "bumper runs", "best bumper RPR",
         "last bumper SP", "flat runs", "best recent flat RPR", "last SP, any code", "days since any run", "trainer win rate in these races",
         "trainer win rate with first-timers"] + [f"race type: {k}" for k in KINDS]
NAMES = BASE + ["hurdle"] + MORE + EXTRA
COLS = [k for k, c in enumerate(NAMES) if c not in RACE_LEVEL and c != "hurdle" and not c.startswith("race type")]
WHAT = "GB NON-handicap hurdles and chases (novices, maidens, conditions, graded; no hunter chases)"
BANDS = ((1, 2), (2, 3.5), (3.5, 6), (6, 10), (10, 18), (18, 30))


class _Past:
    __slots__ = ("rpr", "best", "wins", "b_runs", "b_best", "b_sp", "f_runs", "f_rpr", "sp", "day", "jumps")

    def __init__(self):
        self.rpr, self.f_rpr, self.best = deque(maxlen=6), deque(maxlen=6), {}
        self.wins = self.b_runs = self.f_runs = self.jumps = 0
        self.b_best = self.b_sp = self.sp = math.nan
        self.day = None


def extras(hist_path: str, d: dict, last: str, extra=()) -> np.ndarray:
    """The EXTRA figures for every runner in d, each race read BEFORE it is learnt from. extra: runners in races still to come (same columns)."""
    db = sqlite3.connect(hist_path, timeout=60)
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    out = np.full((len(at), len(EXTRA)), np.nan, np.float32)
    past, tr, first = {}, {}, {}

    def flush(rs, learn=True):
        if not rs:
            return
        day, c, hcap, kind = date.fromisoformat(str(rs[0][2])[:10]).toordinal(), code(str(rs[0][3] or "")), rs[0][4], rs[0][5]
        for x in rs:
            i = at.get((x[0], x[1]))
            if i is None:
                continue
            h, t = past.get(x[1]) or _Past(), x[6]
            rp = list(h.rpr)
            out[i] = [rp[0] if rp else np.nan, max(rp[:3]) if rp else np.nan, max(rp) if rp else np.nan, h.best.get(c, np.nan), h.wins, h.b_runs, h.b_best,
                      h.b_sp, h.f_runs, max(h.f_rpr) if h.f_rpr else np.nan, h.sp, day - h.day if h.day else np.nan,
                      tr[t].get() if t in tr else 0.1, first[t].get() if t in first else 0.1] + [kind == k for k in KINDS]
        for x in rs if learn else ():
            won, sp, r = x[7] == 1 and not x[8], _f(x[9]), _f(x[10])
            h = past.setdefault(x[1], _Past())
            if c in ("H", "C"):
                if x[6] and not hcap:
                    tr.setdefault(x[6], Rate()).add(won)
                if x[6] and not h.jumps:
                    first.setdefault(x[6], Rate()).add(won)
                h.jumps += 1
                h.wins += won
                if r > 0:
                    h.rpr.appendleft(r)
                    h.best[c] = max(r, h.best.get(c, 0))
            elif c == "B":
                h.b_runs += 1
                h.b_best = r if r > 0 and not h.b_best >= r else h.b_best
                h.b_sp = math.log(sp) if sp > 1 else math.nan
            else:
                h.f_runs += 1
                if r > 0:
                    h.f_rpr.appendleft(r)
            h.sp, h.day = math.log(sp) if sp > 1 else math.nan, day
    cur, batch = None, []
    for x in db.execute("SELECT ra.race_id, ru.horse_id, ra.date, ra.type, ra.hcap, ra.rtype, ru.trainer_id, ru.pos, ru.nf, ru.sp, ru.rpr FROM runs ru"
                        " JOIN races2 ra USING(race_id) WHERE ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id", (last,)):
        if x[0] != cur:
            flush(batch)
            cur, batch = x[0], []
        batch.append(x)
    flush(batch)
    db.close()
    todo: dict = {}
    for x in extra:
        todo.setdefault(x[0], []).append(x)
    for rs in todo.values():      # figures only: with no result in it, an unrun race must not be learnt from
        flush(rs, learn=False)
    return out


def fit(d: dict, rounds: int = 500, names: list | None = None, cols: list | None = None, seed: int = 7) -> dict:
    """As ownsp.fit, but 100/1 shots (there are lots here) count for less, and the levelling is done price band by price band."""
    import lightgbm as lgb
    names, cols = names or NAMES, cols or COLS
    X, ids, ok, bsp = against_race(d["X"], d["ids"], cols), d["ids"], whole(d), np.clip(d["bsp"], 1.01, 1000)
    lq = -np.log(bsp)
    y = np.clip(lq - (np.bincount(ids, lq) / np.bincount(ids))[ids], -5, 5)
    tr, lv = ok & (d["year"] <= 2023), ok & (d["year"] == 2024)
    ds = lgb.Dataset(X[tr], label=y[tr], weight=np.sqrt(np.clip(1 / bsp[tr], 0.01, 1)), params={"max_bin": 127, "verbose": -1})
    m = lgb.train({"objective": "l2", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 100, "feature_fraction": 0.6,
                   "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 5, "num_threads": 1, "verbose": -1, "seed": seed}, ds, rounds)
    p = share(m.predict(X), ids)[lv]
    knots, shift = [], []
    for part in np.array_split(np.argsort(p), 12):
        knots.append(float(np.log(p[part].mean())))
        shift.append(float((1 / bsp[lv][part]).sum() / p[part].sum()))
    names, gain = names + [f"{names[k]} v the race" for k in cols], m.feature_importance("gain")
    return dict(trees=m.model_to_string(), knots=knots, shift=shift, cols=[int(k) for k in cols], top=[names[k] for k in np.argsort(-gain)[:10]])


def apply(model: dict, d: dict) -> np.ndarray:
    import lightgbm as lgb
    p = share(lgb.Booster(model_str=model["trees"]).predict(against_race(d["X"], d["ids"], model.get("cols", COLS))), d["ids"])
    return 1 / np.clip(p * np.interp(np.log(p), model["knots"], model["shift"]), 0.001, 0.95)


def where(b: dict, sp: np.ndarray, runs: np.ndarray) -> str:
    """The judged bets, split up. Not judged. runs = jumps runs before today."""
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in b["course"]], bool)
    J = ~np.isnan(sp) & (b["best"] <= MAXP) & (b["best"] >= EDGE * sp)
    v, hur = value(b["best"], b["bsp"]), b["F"][:, 0] == 1
    out = ["\n4. WHERE THE BETS COME FROM (not judged)"]
    for lab, m in (("hurdles", hur), ("chases", ~hur), ("first run over jumps", runs == 0), ("1-3 runs over jumps", (runs >= 1) & (runs <= 3)),
                   ("4+ runs over jumps", runs >= 4)):
        bits = [f"{s} {v[q].mean():+.1%} (give or take {give_take(v[q], b['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"{s} too few (n{int(q.sum())})"
                for s, q in (("test", J & m & ~held), ("held-back", J & m & held))]
        out.append(f"  {lab}: " + " · ".join(bits))
    return "\n".join(out)


def run(hist_path: str, base, hasrun: bool = False) -> str:
    last = "2027-01-01" if steam.FINAL else "2026-01-01"
    d = ownsp.table(hist_path, base, last=last, hcap=0)
    print("  adding bumper form, flat form and ratings", flush=True)
    d["X"] = np.hstack([d["X"], extras(hist_path, d, last)])
    ok = whole(d)
    print("  races to learn from: " + " · ".join(f"{y} {len(set(d['race'][ok & (d['year'] == y)]))}" for y in range(2016, 2025)), flush=True)
    print("  learning", flush=True)
    m = fit(d)
    ours = {(r, h): (p, n) for r, h, p, n in zip(d["race"], d["horse"], apply(m, d), d["X"][:, BASE.index("n_jumps")])}
    del d
    print("  our prices are made - now reading the bookies'", flush=True)
    b, why = bspguess.load(hist_path, base, hcap=0)
    got = [ours.get((r, h), (np.nan, np.nan)) for r, h in zip(b["race"], b["horse"])]
    sp, runs = np.array([g[0] for g in got], float), np.array([g[1] for g in got], float)
    if hasrun:
        sp = np.where(runs > 0, sp, np.nan)      # first-timers: not priced, not shown, not bet
    txt = ownsp.report(b, sp, why, m["top"], WHAT + (" - ONLY HORSES THAT HAVE ALREADY RUN OVER JUMPS" if hasrun else ""), BANDS)
    cut = "\nWHAT OUR PRICE LEANS ON MOST"
    txt = txt.replace(cut, where(b, sp, runs) + "\n" + cut)
    if steam.FINAL:
        txt = ownsp.opened(hist_path, "--novsp --hasrun" if hasrun else "--novsp") + "\n" + txt.replace("tried on 2025 against", "FINAL CHECK on 2026 against")
    return txt
