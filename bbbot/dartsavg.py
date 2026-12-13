"""Darts model v1: player strength from 3-dart AVERAGES (Mastercaller), tested walk-forward against Betfair.

Rating (per player, only matches BEFORE the one being priced - strictly earlier days, so no peeking):
  weighted mean of his recent 3-dart averages, each match's weight halving every HALF_LIFE matches, pulled towards
  PRIOR_AVG with the weight of PRIOR_N matches (a player with 2 matches isn't trusted like one with 200).
Win chance: logistic(c x rating difference), c fitted on train.
Blends (fitted on train only, frozen for test):
  avg-blend  logistic(a x logit(opening price) + b x avg difference)
  triple     logistic(a x logit(opening price) + b x avg difference + e x Elo difference)
Then the same report as dartself: log loss vs the market, bets when the OPENING price is EDGE x our fair price,
per year, 'vs same price', and the same picks judged at the last pre-play price."""
from __future__ import annotations

import math
from collections import defaultdict

from .dartself import (EDGE, MIN_MATCHES, SPLIT, _avg_ll, _bucket, _line, _logit, elo_pass, fit as elo_fit,
                       market_prob, matches, norm)

HALF_LIFE = 15
PRIOR_AVG = 85.0
PRIOR_N = 3
MIN_AVG_MATCHES = 5
CAP = 10.0


def _mc_rows(db):
    from .dartsmc import ensure
    ensure(db)
    return db.execute("""SELECT day, p1_name, p1_avg, p2_name, p2_avg FROM mc_match
                         WHERE p1_avg IS NOT NULL AND p2_avg IS NOT NULL AND winner > 0 ORDER BY day""").fetchall()


def attach_ratings(ms, mc_rows, half_life=HALF_LIFE, prior=PRIOR_AVG, prior_n=PRIOR_N):
    """For every Betfair match add 'ar' (both players' average ratings) and 'an' (their counts of rated matches),
    using only Mastercaller matches on EARLIER days. Events run in date order; on a day, Betfair matches are
    priced before that day's Mastercaller results are added."""
    decay = 0.5 ** (1 / half_life)
    s, w, n = defaultdict(float), defaultdict(float), defaultdict(int)

    def rating(p):
        return (s[p] + prior * prior_n) / (w[p] + prior_n)

    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(r[0], 1, j) for j, r in enumerate(mc_rows)]
    events.sort()
    out = [dict(m) for m in ms]
    for _, kind, k in events:
        if kind == 0:
            a, b = out[k]["p"]
            out[k]["ar"] = (rating(a), rating(b))
            out[k]["an"] = (n[a], n[b])
        else:
            _, n1, a1, n2, a2 = mc_rows[k]
            for name, avg in ((norm(n1), a1), (norm(n2), a2)):
                s[name] = s[name] * decay + avg
                w[name] = w[name] * decay + 1
                n[name] += 1
    return out


def _p(m, a, b, e, c_only=None):
    """Our chance for player 0. c_only: averages alone (logistic(c x diff))."""
    diff = m["ar"][0] - m["ar"][1]
    if c_only is not None:
        return 1 / (1 + math.exp(-c_only * diff))
    pm = market_prob(m["open"])
    if pm is None:
        return None
    z = a * _logit(pm) + b * diff + e * m["elo_diff"] / 400 * math.log(10)
    return 1 / (1 + math.exp(-z))


def _ok(m, min_m=MIN_MATCHES):
    return min(m["an"]) >= MIN_AVG_MATCHES and min(m["n"]) >= min_m


def fit(rows, split=SPLIT) -> dict:
    train = [m for m in rows if m["day"] < split and _ok(m)]
    withm = [m for m in train if market_prob(m["open"]) is not None]

    def ll(fn, data):
        return _avg_ll([(fn(m), m["won"][0]) for m in data])

    c = min((x / 200 for x in range(1, 41)), key=lambda c: ll(lambda m: _p(m, 0, 0, 0, c_only=c), train))
    grid_a = [x / 10 for x in range(2, 13)]
    grid_b = [x / 200 for x in range(0, 31)]
    a2, b2 = min(((a, b) for a in grid_a for b in grid_b), key=lambda ab: ll(lambda m: _p(m, ab[0], ab[1], 0), withm))
    grid_e = [x / 20 for x in range(0, 9)]
    a3, b3, e3 = min(((a, b, e) for a in grid_a for b in grid_b[::2] for e in grid_e),
                     key=lambda t: ll(lambda m: _p(m, *t), withm))
    return {"c": c, "avg": (a2, b2, 0.0), "triple": (a3, b3, e3), "train_n": len(withm)}


def prepare(db):
    ms = matches(db)
    if not ms:
        return None, None
    ef = elo_fit(ms)
    rows = elo_pass(ms, ef["k"])
    for r in rows:
        r["elo_diff"] = r["diff"]
    from .dartself import name_map
    mc = _mc_rows(db)
    nm = name_map({p for r in rows for p in r["p"]}, {norm(x) for r in mc for x in (r[1], r[3])})
    for r in rows:
        r["p"] = [nm.get(p, p) for p in r["p"]]
    return attach_ratings(rows, mc), ef


def report(rows, split=SPLIT) -> str:
    out = [f"DARTS AVERAGES MODEL (Mastercaller 3-dart averages) · train < {split}"]
    if not rows:
        return "\n".join(out + ["No darts matches yet."])
    rated = [m for m in rows if min(m["an"]) > 0]
    out.append(f"Betfair matches where both players have Mastercaller averages before the match: "
               f"{len(rated)} of {len(rows)} ({len(rated) / len(rows):.0%})")
    if len(rated) / len(rows) < 0.5:
        out.append("⚠ under half link to Mastercaller - names or coverage don't match well; treat with care.")
    f = fit(rows, split)
    out.append(f"fitted on train ({f['train_n']} matches): averages alone c={f['c']:.3f} per point of average · "
               f"avg-blend a={f['avg'][0]:.1f} b={f['avg'][1]:.3f} · triple a={f['triple'][0]:.1f} "
               f"b={f['triple'][1]:.3f} elo={f['triple'][2]:.2f}  (b or elo 0 = adds nothing)")
    test = [m for m in rows if m["day"] >= split and _ok(m) and market_prob(m["open"]) and market_prob(m["pre"])]
    if len(test) < 1000:
        out.append(f"⚠ only {len(test)} test matches - small sample.")
    models = {
        "market opening": lambda m: market_prob(m["open"]),
        "market last pre-play": lambda m: market_prob(m["pre"]),
        "Elo alone": lambda m: m["elo"],
        "averages alone": lambda m: _p(m, 0, 0, 0, c_only=f["c"]),
        "avg-blend (open+avg)": lambda m: _p(m, *f["avg"]),
        "triple (open+avg+Elo)": lambda m: _p(m, *f["triple"]),
    }
    out += ["", "LOG LOSS on test matches (lower = better)"]
    for label, fn in models.items():
        out.append(f"  {label:24} {_avg_ll([(fn(m), m['won'][0]) for m in test]):.4f}  (n {len(test)})")

    base = defaultdict(lambda: [0, 0])
    for m in test:
        for i in (0, 1):
            base[_bucket(m["open"][i])][0] += m["won"][i]
            base[_bucket(m["open"][i])][1] += 1
    for label in ("averages alone", "avg-blend (open+avg)", "triple (open+avg+Elo)"):
        picks, at_pre = defaultdict(list), []
        for m in test:
            p0 = models[label](m)
            for i, pi in ((0, p0), (1, 1 - p0)):
                price = m["open"][i]
                if price and 1.01 <= price <= CAP and price >= EDGE / pi:
                    picks[m["day"][:4]].append((price, m["won"][i]))
                    if m["pre"][i]:
                        at_pre.append((m["pre"][i], m["won"][i]))
        out += ["", f"BETS: {label} vs OPENING price (>= {EDGE:.2f} x our price, max {CAP:.0f})"]
        for y in sorted(picks) + ["ALL"]:
            ps = [x for v in picks.values() for x in v] if y == "ALL" else picks[y]
            out.append(_line(y, ps, base))
        out.append(_line("@pre", at_pre, defaultdict(lambda: [0, 0])).replace(" vs same price 0.00", "")
                   + "   <- same picks at the last pre-play price")
    return "\n".join(out)


def run(db) -> str:
    rows, _ = prepare(db)
    return report(rows) if rows else "No darts matches yet - run dartsbfdl first."
