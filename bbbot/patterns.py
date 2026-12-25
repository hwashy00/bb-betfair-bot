"""Harry 25 Dec: 'can't we take every horse that gets backed in 4 years in handicaps, spot the pattern'.

Four years of night-before bookie prices don't exist: they start on 17 March 2025. So: every GB jumps handicap runner since then, its 6pm price and its
Betfair SP. Horses that got backed against horses AT THE SAME PRICE that didn't, on everything known the night before.
  1. single things;
  2. PAIRS of things ('down in class AND quickest on times'), about a thousand of them. A pair is only kept if it shows on BOTH halves of the
     tracks by more than the give or take, and beats both of its parts on their own. The results are also shuffled, to show how many would be kept by luck.
  3. THE EXAM, Irish handicaps 2025, which it never learns from.

JUDGED, written down before running, on IRELAND 2025 (BB_FINAL=1 opens 2026 once):
  A. DO THE PATTERNS HOLD? Horses fitting any kept 'gets backed' pair go off shorter than same-priced horses, by more than the give or take, on both
     halves of the tracks, 100+ horses on each.
  B. DO THEY SHARPEN THE PRICE? The bookies' price + rule L's price + everything above gets closer to SP than the bookies' + rule L's alone, on both
     halves, and overall by more than the give or take.
Rule L already passed in both countries and both years, so profit on these bets proves nothing new and isn't judged: what counts is A and B. Even a
pass on both only earns a place next to rule L on paper."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import backed, bspguess, missed, ownlive, ownsp, steam
from .backed import BANDS, _top, halves, z_gt
from .bspguess import CAP, MAXP, value
from .market2h import give_take

EACH, TOP, SAME, SHUFFLES = 60, 10, 0.6, 5
NAMES = ownsp.BASE + ["hurdle"] + ownsp.MORE


def things(X: np.ndarray, ids: np.ndarray, fair: np.ndarray, P: np.ndarray, rank: np.ndarray) -> dict:
    """{thing: yes/no per runner}, all known at 6pm the night before. X: ownsp's columns; rank: place on similar-track times, 0 = none."""
    c = {n: X[:, k] for k, n in enumerate(NAMES)}
    z = lambda n, v=0.0: np.where(np.isnan(c[n]), v, c[n])  # noqa: E731
    was = np.where(np.isnan(c["last SP"]), np.nan, c["last SP"] - np.log(fair))
    move, near, ran = P[:, bspguess.PRICES.index("move since the first prices")], z("beaten last time", 99) <= 10, z("n_jumps") > 0
    return {
        "won last time": z("lto_won") == 1, "beaten under 3 lengths last time": (z("beaten last time", 99) < 3) & (z("lto_won") != 1) & ran,
        "beaten 20+ lengths last time": z("beaten last time") >= 20, "didn't finish last time": z("pos1") == 99,
        "4th or worse last two runs": (z("pos1") >= 4) & (z("pos2") >= 4), "had an excuse last time (wrong sort of track)": z("last_excused") == 1,
        "last run was its first back": z("last_firstback") == 1, "carried top weight last time": z("last_topweight") == 1,
        "HOT FORM last time": near & (z("hot_w") >= 1), "COLD FORM last time": near & (z("hot_n") >= 2) & (z("hot_w") == 0),
        "best rating last time in the race": _top(c["last RPR v mark"], ids), "best recent rating in the race": _top(c["best of last 3 RPRs v mark"], ids),
        "has run well above this mark": z("best of last 6 RPRs v mark", -99) >= 8, "never run up to this mark lately": z("best of last 6 RPRs v mark", 99) <= -5,
        "mark down 4lb+ over two runs": z("rating_chg2") <= -4, "mark up 4lb+ over two runs": z("rating_chg2") >= 4,
        "quickest on times at similar tracks": rank == 1, "2nd or 3rd quickest on times": (rank == 2) | (rank == 3),
        "up in class": z("cls_chg") < 0, "down in class": z("cls_chg") > 0, "up in trip 3f+": z("trip_chg") >= 3, "down in trip 3f+": z("trip_chg") <= -3,
        "won at this trip": z("trip_w") >= 1, "never run at this trip": (z("trip_runs") == 0) & ran, "won on this ground": z("go_w") >= 1,
        "never run on this ground": (z("go_runs") == 0) & ran, "ran well at this sort of track": z("shp_rw") >= 1, "never run at this sort of track": (z("shp_runs") == 0) & ran,
        "first handicap": z("n_hcap") == 0, "4 or fewer runs over jumps": z("n_jumps") <= 4, "20+ runs over jumps": z("n_jumps") >= 20,
        "new to hurdles / fences": (z("n_code") == 0) & ran, "back after 150+ days off": z("days_off") >= 150, "ran in the last 14 days": z("days_off", 99) <= 14,
        "goes well fresh, and is fresh": (z("days_off") >= 60) & (z("fresh_pl") >= 1), "aged 6 or under": z("age", 7) <= 6, "aged 10+": z("age", 7) >= 10,
        "top weight": _top(c["wt"], ids), "bottom weight": _top(-c["wt"], ids), "claimer takes 5lb+ off": z("claim") >= 5,
        "top jockey (16%+)": z("jockey win rate", 0.1) >= 0.16, "better jockey than last time": z("jockey change") >= 0.05, "worse jockey than last time": z("jockey change") <= -0.05,
        "yard's win rate 16%+": z("trainer win rate", 0.1) >= 0.16, "cold yard (under 7%)": z("trainer win rate", 0.1) < 0.07,
        "went off a lot shorter last time": z_gt(-was, 0.7), "went off a lot bigger last time": z_gt(was, 0.7),
        "already shortened 10%+ by 6pm": move >= 0.095, "already drifted 10%+ by 6pm": move <= -0.095}


def moved(b: dict) -> tuple[np.ndarray, np.ndarray]:
    """(how much shorter each horse went off than others at the same 6pm price; which horses count: 33/1 or shorter)"""
    ok, v = b["fair"] <= 34, np.minimum(b["fair"] / b["bsp"], CAP) - 1
    band, x = np.digitize(b["fair"], BANDS), np.zeros(len(v))
    for k in set(band[ok]):
        m = ok & (band == k)
        x[m] = v[m] - v[m].mean()
    return x, ok


def _mean(x: np.ndarray, m: np.ndarray, rid: np.ndarray, n_races: int) -> tuple[float, float]:
    """(average, give or take), as market2h.give_take but quick enough for thousands of goes."""
    y = x[m]
    s = np.bincount(rid[m], weights=y - y.mean(), minlength=n_races)
    return float(y.mean()), 2 * float(np.sqrt((s ** 2).sum())) / len(y)


def find(T: dict, x: np.ndarray, ok: np.ndarray, rid: np.ndarray, held: np.ndarray) -> tuple[list, list, int]:
    """(pairs that get backed, pairs that drift, how many pairs were tried). Each: (move, give or take, horses, thing, thing)."""
    names, nr = list(T), int(rid.max()) + 1
    F = np.array([T[k] & ok for k in names])
    alone = [float(x[f].mean()) if f.any() else 0.0 for f in F]
    up, down, tried = [], [], 0
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            m = F[i] & F[j]
            a, h = m & ~held, m & held
            if min(a.sum(), h.sum()) < EACH or m.sum() > 0.9 * min(F[i].sum(), F[j].sum()):      # too few, or one is just part of the other
                continue
            tried += 1
            (p, g), (q, w) = _mean(x, a, rid, nr), _mean(x, h, rid, nr)
            if min(p, q) > 0 and p > g and q > w and x[m].mean() > max(alone[i], alone[j], 0) + 0.02:
                up.append((*_mean(x, m, rid, nr), int(m.sum()), names[i], names[j]))
            elif max(p, q) < 0 and -p > g and -q > w and x[m].mean() < min(alone[i], alone[j], 0) - 0.02:
                down.append((*_mean(x, m, rid, nr), int(m.sum()), names[i], names[j]))
    return up, down, tried


def pick(pairs: list, T: dict) -> list:
    """The strongest TOP pairs (move less its give or take), leaving out any that is mostly the same horses as a stronger one."""
    out: list = []
    for p in sorted(pairs, key=lambda p: p[1] - abs(p[0])):
        m = T[p[3]] & T[p[4]]
        if all((m & (T[q[3]] & T[q[4]])).sum() <= SAME * min(m.sum(), (T[q[3]] & T[q[4]]).sum()) for q in out):
            out.append(p)
        if len(out) == TOP:
            break
    return out


def luck(T: dict, x: np.ndarray, ok: np.ndarray, rid: np.ndarray, held: np.ndarray, band: np.ndarray) -> float:
    """How many pairs would be kept if the results had nothing to do with the horses: the same moves dealt out again at random within each price band."""
    r, got = np.random.default_rng(5), 0
    for _ in range(SHUFFLES):
        y = x.copy()
        for k in set(band[ok]):
            i = np.flatnonzero(ok & (band == k))
            y[i] = x[r.permutation(i)]
        u, d, _n = find(T, y, ok, rid, held)
        got += len(u) + len(d)
    return got / SHUFFLES


def singles(b: dict, T: dict, ours: np.ndarray) -> str:
    x, ok = moved(b)
    held, rid = halves(b["course"]), np.unique(b["race"].astype(str), return_inverse=True)[1]
    r = b["fair"] / b["bsp"]
    bk, dr = ok & (r >= 1.10), ok & (r <= 1 / 1.10)
    gap = np.nan_to_num(np.log(b["fair"] / ours))
    allT = {"RULE L'S PRICE 25%+ shorter than the bookies'": gap >= np.log(1.25), "RULE L'S PRICE 25%+ bigger than the bookies'": gap <= -np.log(1.25)} | T
    got = []
    for k, f in allT.items():
        a, h = ok & f & ~held, ok & f & held
        if min(a.sum(), h.sum()) >= EACH and np.sign(x[a].mean()) == np.sign(x[h].mean()):
            mv, g = _mean(x, a | h, rid, int(rid.max()) + 1)
            if abs(mv) > g:
                got.append((mv, f"     {k}: {abs(mv):.0%} {'shorter' if mv > 0 else 'bigger'} (give or take {g:.0%}) · {f[bk].mean():.0%} of the backed ones, {f[dr].mean():.0%} of the drifters"))
    out = [f"1. SINGLE THINGS. GB handicaps, {len(set(b['race']))} races, {int(ok.sum())} horses at 33/1 or shorter · {int(bk.sum())} got backed 10%+, {int(dr.sum())} drifted 10%+",
           "  'shorter' = goes off that much shorter than other horses at the same 6pm price. Only listed if both halves of the tracks agree."]
    for lab, sel in (("GETS BACKED", sorted((g for g in got if g[0] > 0), reverse=True)), ("DRIFTS", sorted(g for g in got if g[0] < 0))):
        out += [f"  {lab}:"] + ([s for _m, s in sel] or ["     nothing clear"])
    return "\n".join(out)


def pairs(b: dict, T: dict) -> tuple[str, list, list]:
    x, ok = moved(b)
    held, rid = halves(b["course"]), np.unique(b["race"].astype(str), return_inverse=True)[1]
    print("  trying every pair", flush=True)
    up, down, tried = find(T, x, ok, rid, held)
    chance = luck(T, x, ok, rid, held, np.digitize(b["fair"], BANDS))
    U, D = pick(up, T), pick(down, T)
    out = [f"\n2. PAIRS. {tried} tried, {len(up) + len(down)} kept ({len(up)} get backed, {len(down)} drift) · with the results shuffled, luck alone keeps {chance:.1f}",
           f"  the strongest {TOP} of each, leaving out near-copies:"]
    for lab, ps in (("GETS BACKED", U), ("DRIFTS", D)):
        out += [f"  {lab}:"] + ([f"     {i} + {j}: {abs(m):.0%} {'shorter' if m > 0 else 'bigger'} (give or take {g:.0%}, n{n})" for m, g, n, i, j in ps] or ["     none"])
    return "\n".join(out), U, D


def full(T: dict, ps: list) -> dict:
    return T | {f"{i} + {j}": T[i] & T[j] for _m, _g, _n, i, j in ps}


def _with_gap(b: dict, ours: np.ndarray) -> dict:
    gap = np.clip(np.nan_to_num(np.log(b["fair"] / ours)), -1.5, 1.5)
    return b | {"X": np.column_stack([b["X"], gap, np.maximum(gap, 0)])}


def exam(e: dict, Q: dict, ours: np.ndarray, U: list, D: list, new: np.ndarray, plain: np.ndarray, where: str) -> str:
    """Part 3. new: our guess at SP with everything in it; plain: the bookies' price and rule L's only."""
    x, ok = moved(e)
    held, race, bsp, best = halves(e["course"]), e["race"], e["bsp"], e["best"]
    rid = np.unique(race.astype(str), return_inverse=True)[1]
    out = [f"\n3. THE EXAM: {where}, {len(set(race))} races, {len(bsp)} horses"]
    fits = {}
    for lab, ps, s in (("gets backed", U, 1), ("drifts", D, -1)):
        out.append(f"  THE '{lab.upper()}' PAIRS over there:")
        any_ = np.zeros(len(x), bool)
        for _m, _g, _n, i, j in ps:
            m = ok & Q[i] & Q[j]
            any_ |= m
            if m.sum() < 30:
                out.append(f"     {i} + {j}: too few (n{int(m.sum())})")
                continue
            mv, g = _mean(x, m, rid, int(rid.max()) + 1)
            out.append(f"     {i} + {j}: {abs(mv):.0%} {'shorter' if mv > 0 else 'bigger'} (give or take {g:.0%}, n{int(m.sum())}) -> "
                       + ("HELD" if s * mv > g else "right way, could be luck" if s * mv > 0 else "WRONG WAY"))
        fits[s] = any_
    hs = [(lab, h & fits[1]) for lab, h in (("test", ~held), ("held-back", held))]
    few = min(m.sum() for _l, m in hs) < bspguess.MIN_N
    res = [_mean(x, m, rid, int(rid.max()) + 1) if m.any() else (0.0, 1.0) for _l, m in hs]
    line = " · ".join(f"{lab} {mv:+.1%} (give or take {g:.1%}, n{int(m.sum())})" for (lab, m), (mv, g) in zip(hs, res))
    out.append(f"  ANY 'gets backed' pair (judged), + = shorter than same-priced horses: {line}")

    small = np.minimum(np.minimum(new, plain), e["fair"]) <= MAXP
    miss = lambda p: np.abs(np.log(p / bsp))  # noqa: E731
    off = lambda p: f"{np.exp(np.median(miss(p)[small])) - 1:.0%}"  # noqa: E731
    has = ~np.isnan(ours)
    out += ["\n  HOW FAR FROM SP (0% = spot on)", f"     bookies at 6pm {off(e['fair'])} · rule L's price {np.exp(np.median(miss(np.where(has, ours, 1))[small & has])) - 1:.0%} · the two mixed {off(plain)} · mixed + the patterns {off(new)}"]
    gain = miss(plain) - miss(new)
    gs = [float(gain[small & h].mean()) for h in (~held, held)]
    sure = gain[small].mean() > give_take(gain[small], race[small])
    base = miss(plain)[small].mean()
    out.append("     do the patterns help? average miss " + " · ".join(f"{lab} {'smaller' if g > 0 else 'BIGGER'} by {abs(g) / base:.1%}" for lab, g in zip(("test", "held-back"), gs))
               + f" · by more than the give or take {'yes' if sure else 'NO'}")

    v, L = value(best, bsp), (best <= MAXP) & has & (best >= ownsp.EDGE * np.nan_to_num(ours, nan=1e9))
    agree = best >= backed.EDGE * new

    def row(lab, m):
        if m.sum() < 30:
            return f"     {lab}: too few (n{int(m.sum())})"
        h = lambda q: f"{v[q].mean():+.1%}" if q.sum() >= 30 else "too few"  # noqa: E731
        return (f"     {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}; test {h(m & ~held)}, held-back {h(m & held)}) · "
                f"went off shorter {(bsp[m] < best[m]).mean():.0%} · {int(e['won'][m].sum())} won v {(1 / bsp[m]).sum():.1f} expected")
    out += ["\n  RULE L'S BETS, SPLIT (to look at only) · best bookie price v SP", row("all of them", L), row("the mixed price agrees (10%+ over it too)", L & agree),
            row("the mixed price doesn't", L & ~agree), row("fits a 'gets backed' pair", L & fits[1]), row("fits a 'drifts' pair", L & fits[-1]),
            row("NOT rule L bets, but 10%+ over the mixed price", ~L & agree & (best <= MAXP))]
    a = "TOO FEW TO JUDGE" if few else "YES" if all(mv > g for mv, g in res) else "NO"
    out += ["\nJUDGED:", f"  A. do the patterns hold in Ireland? {a if U else 'NO - none were kept'}", f"  B. do they sharpen the price? {'YES' if min(gs) > 0 and sure else 'NOT PROVEN'}"]
    return "\n".join(out)


def gather(hist_path: str, base, region: str, years: tuple, figs: dict) -> tuple[dict, dict, np.ndarray]:
    """(night-before prices, the things, rule L's price) for one country's handicaps."""
    lo, hi = f"{years[0]}-01-01", f"{years[-1] + 1}-01-01"
    m = ownlive.model(hist_path, base, region)
    d = ownsp.table(hist_path, base, first=lo, last=hi, region=region)
    if not len(d["race"]):
        return {}, {}, np.zeros(0)
    sp = ownsp.apply(m, d)
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    parts = []
    for y in years:
        print(f"  the bookies' prices, {region} {y}", flush=True)
        parts.append(bspguess.load(hist_path, base, y, region=region)[0])
    b = {k: np.concatenate([p[k] for p in parts]) for k in ("race", "horse", "course", "bsp", "won", "best", "fair", "X")}
    b["now"] = [x for p in parts for x in p["now"]]
    if not len(b["race"]):
        return {}, {}, np.zeros(0)
    ix = np.array([at.get(k, -1) for k in zip(b["race"], b["horse"])], int)
    X = np.where((ix >= 0)[:, None], d["X"][np.maximum(ix, 0)], np.nan)
    ours = np.where(ix >= 0, sp[np.maximum(ix, 0)], np.nan)
    db = sqlite3.connect(hist_path, timeout=60)
    days = dict(db.execute("SELECT race_id, date FROM races2 WHERE date >= ?", (lo,)))
    db.close()
    rank = missed.ranks(b["race"], b["horse"], b["course"], [days.get(r, lo) for r in b["race"]], figs)["any"]
    return b, things(X, np.unique(b["race"].astype(str), return_inverse=True)[1], b["fair"], b["X"], rank), ours


def run(hist_path: str, base) -> str:
    print("  every past run's time figure", flush=True)
    figs = ownlive.quick(hist_path)
    b, T, ours = gather(hist_path, base, "GB", (2025, 2026), figs)
    if not b or len(b["bsp"]) < 200:
        return "Not enough GB handicaps with night-before prices."
    txt = singles(b, T, ours)
    more, U, D = pairs(b, T)
    txt += "\n" + more
    y = 2026 if steam.FINAL else 2025
    e, Q, mine = gather(hist_path, base, "IRE", (y,), figs)
    if not e or len(e["bsp"]) < 200:
        return txt + "\n\nNot enough Irish handicaps with night-before prices."
    R, S, bg, eg = full(T, U + D), full(Q, U + D), _with_gap(b, ours), _with_gap(e, mine)
    new, none = backed.guess_sp(backed.learn(R, bg, list(R)), S, eg), {"-": np.zeros(len(b["bsp"]), bool)}
    plain = backed.guess_sp(backed.learn(none, bg, ["-"]), {"-": np.zeros(len(e["bsp"]), bool)}, eg)
    txt += "\n" + exam(e, Q, mine, U, D, new, plain, f"IRISH handicaps {y}")
    return (ownsp.opened(hist_path, "--patterns (Ireland)") + "\n" if steam.FINAL else "") + txt
