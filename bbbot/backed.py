"""Harry 25 Dec: 'get them to compare the bookie night before prices and the BSP, you figure out why the BSP is shorter and what gets backed'.

Jumps NON-handicaps, no hunter chases. This one STARTS from the bookies' 6pm price and asks which horses go off shorter than it. Learnt on every
GB race with night-before prices (17 March 2025 on), type by type to look at, all together for the rule - novice chases alone are only 80-odd
races, far too few to learn from. The exam is IRELAND, which it never sees while learning.

  1. WHAT GETS BACKED: for each reason, how the bookies' price (margin out) did against SP next to other horses at the same price. Only reasons
     pointing the same way on both halves of the GB tracks are listed.
  2. THE RULE: all the reasons weighed together (a straight-line fit), plus the shape of the market, give a guess at SP.

JUDGED, written down before running, on IRELAND 2025: back when the price is 10%+ bigger than the SP we guess, 20/1 or shorter. On BOTH halves
of the tracks: 100+ bets, worth over 0 by more than the give or take at the best price - AND the same at the main bookies one at a time.
If it passes, BB_FINAL=1 opens Ireland 2026 once.

First go (evening of 25 Dec): too few bets to judge (50 / 66), but our guess was closer to SP than the bookies, 46% out v 50%.
SECOND GO ('have we not done hot form or anything'), four more reasons and then no more: hot form, cold form, race times, the sire's record.
Written down before running: they are BETTER if the guess gets closer to SP in Ireland 2025 on BOTH halves, and overall by more than the give or
take. Ireland 2025 has now been seen once, so that counts for less than a first look; the bar for a pass hasn't moved."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import bredfor, bspguess, irish, missed, nhguide, novsp, ownsp, sirescore, steam
from .bspguess import CAP, MAXP, MIN_N, value
from .factors import code
from .market2h import give_take
from .nhtypes import TYPES, kind
from .shorten import ridge

EDGE, FEW = 1.10, 40
BANDS = (0, 2, 3, 4.5, 7, 11, 16, 22, 34, 1e9)


def _top(x: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """The best figure in its race, with at least three to compare and nobody level."""
    y = np.where(np.isnan(x), -np.inf, x)
    out, o = np.zeros(len(x), bool), np.lexsort((-y, ids))
    if not len(o):
        return out
    k = ids[o]
    first = np.r_[True, k[1:] != k[:-1]]
    after = np.where(np.r_[first[1:], True], -np.inf, np.r_[y[o][1:], -np.inf])      # the next best in the same race
    out[o[first & (np.bincount(ids, np.isfinite(y))[k] >= 3) & (y[o] > after)]] = True
    return out


def reasons(X: np.ndarray, ids: np.ndarray, fair: np.ndarray, P: np.ndarray, ours: np.ndarray) -> dict:
    """{reason: yes/no per runner}, all known at 6pm the night before. X: novsp.NAMES columns; P: bspguess.PRICES columns."""
    c = {n: X[:, k] for k, n in enumerate(novsp.NAMES)}
    z = lambda n, v=0.0: np.where(np.isnan(c[n]), v, c[n])  # noqa: E731
    new, lf = z("n_jumps") == 0, np.log(fair)
    gap = np.where(np.isnan(ours), 0.0, np.log(fair / np.where(np.isnan(ours), 1.0, ours)))
    was = np.where(np.isnan(c["last SP"]), np.nan, c["last SP"] - lf)      # last time's SP against tonight's price
    move = P[:, bspguess.PRICES.index("move since the first prices")]
    return {
        "first run over jumps": new, "first run over jumps, from a good yard with first-timers": new & (z("trainer win rate with first-timers", 0.1) >= 0.16),
        "first run over jumps, bumper form": new & (z("bumper runs") > 0), "first run over jumps, off the flat": new & (z("flat runs") > 0),
        "2nd run over jumps": z("n_jumps") == 1, "2nd run over jumps, well beaten in the first": (z("n_jumps") == 1) & (z("beaten last time") >= 20),
        "top yard in these races (16%+)": z("trainer win rate in these races", 0.1) >= 0.16, "cold yard in these races (under 7%)": z("trainer win rate in these races", 0.1) < 0.07,
        "top jockey (16%+)": z("jockey win rate", 0.1) >= 0.16, "better jockey than last time": z("jockey change") >= 0.05, "worse jockey than last time": z("jockey change") <= -0.05,
        "won last time": z("lto_won") == 1, "beaten 20+ lengths last time": z("beaten last time") >= 20, "beaten under 3 lengths last time": (z("beaten last time", 99) < 3) & (z("lto_won") != 1) & ~new,
        "went off a lot shorter last time": z_gt(-was, 0.7), "went off a lot bigger last time": z_gt(was, 0.7),
        "best recent rating in the race": _top(c["best of last 3 RPRs"], ids), "best rating last time in the race": _top(c["last RPR"], ids),
        "our price 25%+ shorter than the bookies": gap >= np.log(1.25), "our price 25%+ bigger than the bookies": gap <= -np.log(1.25),
        "back after 150+ days off": z("days since any run") >= 150, "ran in the last 14 days": (z("days since any run", 99) <= 14),
        "up in class": z("cls_chg") < 0, "down in class": z("cls_chg") > 0, "up in trip 3f+": z("trip_chg") >= 3, "down in trip 3f+": z("trip_chg") <= -3,
        "already shortened 10%+ by 6pm": move >= 0.095, "already drifted 10%+ by 6pm": move <= -0.095,
        "the bookies can't agree on it": P[:, bspguess.PRICES.index("how far the bookies disagree")] >= 0.18}


NEW = ("HOT FORM: beaten 10 lengths or less last time and one of the first three has won since", "COLD FORM: ran well last time but 2+ of the first three have run since and none has won",
       "QUICKEST in the race on times at similar tracks", "2nd or 3rd quickest on times at similar tracks", "0-3 runs, by one of the best sires", "0-3 runs, by one of the worst sires")


def four(X: np.ndarray, rank: np.ndarray, sire: np.ndarray, cut: tuple) -> dict:
    """The second go's reasons. rank: place on similar-track times (0 = none). sire: sirescore's score; cut: its bottom and top third in GB."""
    c = {n: np.nan_to_num(X[:, novsp.NAMES.index(n)], nan=v) for n, v in (("hot_w", 0), ("hot_n", 0), ("beaten last time", 99), ("n_jumps", 0))}
    near, few, s = c["beaten last time"] <= 10, c["n_jumps"] <= 3, ~np.isnan(sire)
    return dict(zip(NEW, (near & (c["hot_w"] >= 1), near & (c["hot_n"] >= 2) & (c["hot_w"] == 0), rank == 1, (rank == 2) | (rank == 3),
                          few & s & (np.nan_to_num(sire) >= cut[1]), few & s & (np.nan_to_num(sire) <= cut[0]))))


def z_gt(x: np.ndarray, v: float) -> np.ndarray:
    return np.nan_to_num(x, nan=-1e9) >= v


def halves(course) -> np.ndarray:
    import hashlib
    return np.array([int(hashlib.md5(str(c).encode()).hexdigest(), 16) % 2 == 0 for c in course], bool)


def table(b: dict, R: dict, typ: np.ndarray) -> str:
    """Part 1, on GB."""
    fair, bsp, race, held = b["fair"], b["bsp"], b["race"], halves(b["course"])
    ok, v = fair <= 34, np.minimum(fair / bsp, CAP) - 1
    band, extra = np.digitize(fair, BANDS), np.zeros(len(v))
    for k in set(band[ok]):
        m = ok & (band == k)
        extra[m] = v[m] - v[m].mean()
    out = [f"1. WHAT GETS BACKED BETWEEN 6PM AND THE OFF? GB, {len(set(race))} races, {int(ok.sum())} horses at 33/1 or shorter",
           "  'shorter' = goes off that much shorter than other horses at the same 6pm price. Only listed if both halves of the tracks agree."]
    got = []
    for name, f in R.items():
        a, h = ok & f & ~held, ok & f & held
        if min(a.sum(), h.sum()) >= FEW and np.sign(extra[a].mean()) == np.sign(extra[h].mean()):
            m = a | h
            got.append((extra[m].mean(), give_take(extra[m], race[m]), int(m.sum()), name))
    got.sort(reverse=True)
    for lab, sel in (("GETS BACKED", [g for g in got if g[0] > g[1]]), ("DRIFTS", [g for g in got[::-1] if -g[0] > g[1]])):
        out.append(f"  {lab}:")
        out += [f"     {n}: {abs(x):.0%} {'shorter' if x > 0 else 'bigger'} (give or take {g:.0%}, n{k})" for x, g, k, n in sel] or ["     nothing clear"]
    out.append("\n  BY TYPE (small numbers, to look at only: with this many tries a few will be luck)")
    for t in TYPES:
        rows = []
        for name, f in R.items():
            m = ok & f & (typ == t)
            if m.sum() >= FEW and m.sum() < 0.8 * (ok & (typ == t)).sum():
                x, g = extra[m].mean(), give_take(extra[m], race[m])
                if abs(x) > g:
                    rows.append((x, f"{name} {abs(x):.0%} {'shorter' if x > 0 else 'bigger'} (n{int(m.sum())})"))
        rows.sort(reverse=True)
        out.append(f"  {t}: " + (" · ".join(s for _x, s in (rows if len(rows) <= 6 else rows[:3] + rows[-3:])) or "nothing clear"))
    return "\n".join(out)


def design(R: dict, P: np.ndarray, fair: np.ndarray) -> np.ndarray:
    lf = np.log(fair)
    return np.column_stack([np.array([R[k] for k in R], float).T, P, np.minimum(lf, 1.5), np.maximum(lf - 3, 0)])


def exam(b: dict, sp: np.ndarray, where: str, before: np.ndarray | None = None) -> str:
    """Part 2: the rule in Ireland. before: the guess without the new reasons."""
    best, bsp, race, held = b["best"], b["bsp"], b["race"], halves(b["course"])
    v, ok, J = value(best, bsp), best <= MAXP, (best <= MAXP) & (best >= EDGE * sp)
    small = np.minimum(sp, b["fair"]) <= MAXP
    off = lambda p: f"{np.exp(np.median(np.abs(np.log(p[small] / bsp[small])))) - 1:.0%}"  # noqa: E731

    def h(m):
        return f"{v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}, n{int(m.sum())})" if m.sum() >= 30 else f"too few (n{int(m.sum())})"
    out = [f"\n2. THE RULE, TRIED ON {where}: {len(set(race))} races, {len(bsp)} horses",
           f"  how far from SP: the bookies at 6pm {off(b['fair'])}, our guess {off(sp)}"]
    for lab, m in (("every horse", ok), ("price 0-10% bigger than our guess", ok & (best >= sp) & ~J), ("10%+ BIGGER (judged)", J)):
        out.append(f"  {lab}: test {h(m & ~held)} · held-back {h(m & held)}" + (f" · went off shorter {(bsp[m] < best[m]).mean():.0%} · {int(b['won'][m].sum())} won v "
                                                                               f"{(1 / bsp[m]).sum():.1f} expected" if m.any() else ""))
    if before is not None:
        e = [np.abs(np.log(p / bsp)) for p in (before, sp)]
        m0 = np.minimum(np.minimum(before, sp), b["fair"]) <= MAXP
        gain = e[0] - e[1]
        g = [float(gain[m0 & h].mean()) if (m0 & h).any() else -1.0 for h in (~held, held)]
        sure = gain[m0].mean() > give_take(gain[m0], race[m0])
        J0 = ok & (best >= EDGE * before)
        out += [f"  WITHOUT the four new reasons: our guess {off(before)} from SP · 10%+ bigger: test {h(J0 & ~held)} · held-back {h(J0 & held)}",
                "  DO THE NEW REASONS HELP? average miss " + " · ".join(f"{lab} {'smaller' if x > 0 else 'BIGGER'} by {abs(x) / e[0][m0].mean():.1%}" for lab, x in zip(("test", "held-back"), g))
                + f" · by more than the give or take {'yes' if sure else 'NO'}  ->  " + ("YES, BETTER" if min(g) > 0 and sure else "NOT PROVEN")]
    lines, main = irish.main_bookies(b, sp, EDGE)
    qs = [J & ~held, J & held]
    n = [int(q.sum()) for q in qs]
    top = [bool(k >= MIN_N and v[q].mean() > give_take(v[q], race[q])) for k, q in zip(n, qs)]
    out += ["\nJUDGED:", "  1. best price anywhere: " + (f"TOO FEW TO JUDGE ({n[0]} test, {n[1]} held-back; needs {MIN_N} on each)" if min(n) < MIN_N else "PASSED" if all(top) else "FAILED"),
            "  2. main bookies one at a time: " + ("PASSED" if all(main) else "FAILED") + " · worth: " + " · ".join(lines),
            "  OVERALL: " + ("PASSED" if all(top + main) else "TOO FEW TO JUDGE" if min(n) < MIN_N else "FAILED")]
    return "\n".join(out)


def gather(hist_path: str, base, region: str, years: tuple, figs: dict, ped: dict, cut: tuple | None = None) -> tuple:
    """(night-before prices, reasons, type per runner, the sire cut-offs) for one country."""
    lo, hi = f"{years[0]}-01-01", f"{years[-1] + 1}-01-01"
    d = ownsp.table(hist_path, base, first=lo, last=hi, hcap=0, region=region)
    if not len(d["race"]):
        return {}, {}, np.zeros(0), cut
    d["X"] = np.hstack([d["X"], novsp.extras(hist_path, d, hi)])
    ours = novsp.apply(nhguide.model(hist_path, base), d)
    sire = sirescore.Book().figures(hist_path, d, ped, hi)[:, sirescore.SCORE]
    if cut is None:
        s = sire[~np.isnan(sire) & (np.nan_to_num(d["X"][:, novsp.NAMES.index("n_jumps")]) <= 3)]
        cut = tuple(np.quantile(s, [1 / 3, 2 / 3])) if len(s) >= 300 else (-1e9, 1e9)
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    parts = []
    for y in years:
        print(f"  the bookies' prices, {region} {y}", flush=True)
        parts.append(bspguess.load(hist_path, base, y, hcap=0, region=region)[0])
    b = {k: np.concatenate([p[k] for p in parts]) for k in ("race", "horse", "course", "bsp", "won", "best", "fair", "X")}
    b["now"] = [x for p in parts for x in p["now"]]
    ix = np.array([at.get(k, -1) for k in zip(b["race"], b["horse"])], int)
    X = np.where((ix >= 0)[:, None], d["X"][np.maximum(ix, 0)], np.nan) if len(ix) else np.zeros((0, len(novsp.NAMES)))
    mine = np.where(ix >= 0, ours[np.maximum(ix, 0)], np.nan) if len(ix) else np.zeros(0)
    ids = np.unique(b["race"].astype(str), return_inverse=True)[1]
    db = sqlite3.connect(hist_path, timeout=60)
    what = {r: kind(code(str(t or "")), rt, g) for r, t, rt, g in db.execute("SELECT race_id, type, rtype, grade FROM races2 WHERE hcap=0 AND date >= ?", (lo,))}
    days = dict(db.execute("SELECT race_id, date FROM races2 WHERE hcap=0 AND date >= ?", (lo,)))
    db.close()
    rank = missed.ranks(b["race"], b["horse"], b["course"], [days.get(r, lo) for r in b["race"]], figs)["any"]
    by = np.where(ix >= 0, sire[np.maximum(ix, 0)], np.nan) if len(ix) else np.zeros(0)
    R = reasons(X, ids, b["fair"], b["X"], mine) | four(X, rank, by, cut)
    return b, R, np.array([what.get(r, TYPES[-1]) for r in b["race"]], object), cut


def learn(R: dict, b: dict, names: list) -> dict:
    """What each reason is worth, from past races. Plain numbers, so it can be saved."""
    c, y0, mu, sd = ridge(design({k: R[k] for k in names}, b["X"], b["fair"]), np.minimum(b["fair"] / b["bsp"], CAP))
    return dict(names=list(names), c=[float(x) for x in c], y0=float(y0), mu=[float(x) for x in mu], sd=[float(x) for x in sd])


def guess_sp(m: dict, R: dict, b: dict) -> np.ndarray:
    """Our guess at SP: the bookies' fair price, moved by the reasons."""
    x = (design({k: R[k] for k in m["names"]}, b["X"], b["fair"]) - np.array(m["mu"])) / np.array(m["sd"])
    return np.maximum(b["fair"] / np.clip(m["y0"] + x @ np.array(m["c"]), 0.3, 3.0), 1.01)


def background(hist_path: str, base) -> tuple[dict, dict]:
    """(every past run's time figure, every horse's sire)"""
    from .rules import race_time_flags
    print("  every past run's time figure, and every horse's sire", flush=True)
    db = sqlite3.connect(hist_path, timeout=120)
    figs = missed.figures(race_time_flags(db, tracks=None, source="careers", walk=True), {})
    db.close()
    return figs, bredfor.pedigrees(hist_path, base)


def run(hist_path: str, base) -> str:
    figs, ped = background(hist_path, base)
    b, R, typ, cut = gather(hist_path, base, "GB", (2025, 2026), figs, ped)
    if not b or len(b["bsp"]) < 200:
        return "Not enough GB races with night-before prices."
    txt = table(b, R, typ)
    y = 2026 if steam.FINAL else 2025
    e, Q, _t, _c = gather(hist_path, base, "IRE", (y,), figs, ped, cut)
    if not e or len(e["bsp"]) < 200:
        return txt + "\n\nNot enough Irish races with night-before prices."

    def guess(names):
        return guess_sp(learn(R, b, names), Q, e)
    txt += "\n" + exam(e, guess(list(R)), f"IRELAND {y}", guess([k for k in R if k not in NEW]))
    return (ownsp.opened(hist_path, "--getsbacked (Ireland)") + "\n" if steam.FINAL else "") + txt
