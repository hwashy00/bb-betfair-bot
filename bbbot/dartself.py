"""Darts model v0: an Elo rating built ONLY from Betfair-settled results (who beat whom), tested walk-forward
against Betfair prices. No stats source needed - it tells us whether results alone add anything to the market.

Matches: singles MATCH_ODDS in darts.sqlite, no '- test', nobody withdrawn, a winner settled, in time order.
Ratings update after every match; a match is only predicted from ratings BEFORE it (no look-ahead).

Two prices of our own:
  elo   - pure Elo win chance
  blend - logistic(a * logit(market opening price) + b * Elo difference): the market's early view corrected by
          results. Racing's edge came from a model ON TOP of early prices, not instead of them.
K (Elo speed) and a, b are fitted on TRAIN matches only (before the split date), then frozen for the TEST years.

Bet: back when the Betfair price is 10%+ bigger than our fair price (both players need 20+ rated matches).
Report: ROI (2% commission), A/E, 'vs same price' (our picks' wins / what all runners at the same price won;
>1 = real edge, not just a price band), z, log loss vs the market, and every test year separately."""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .dartsmkt import COMM

SPLIT = "2024-01-01"
MIN_MATCHES = 20
EDGE = 1.10
KS = (16, 24, 32, 48, 64)


def norm(name: str) -> str:
    return re.sub(r"[^a-z ]", "", re.sub(r"\s+", " ", (name or "").lower())).strip()


def matches(db) -> list[dict]:
    """One dict per match, time order, both runners with prices."""
    sql = """SELECT m.market_id, m.day, COALESCE(m.inplay_at, m.sched), r.name, r.won, r.open, r.pre
             FROM dbf m JOIN dbf_run r USING (market_id)
             WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'
               AND m.day >= '2019-01-01' AND m.day <= date('now')
               AND m.market_id NOT IN (SELECT market_id FROM dbf_run WHERE won=-1)
             ORDER BY 3, 1, r.sel"""
    by = defaultdict(list)
    order = []
    for mid, day, t, name, won, op, pre in db.execute(sql):
        if mid not in by:
            order.append((mid, day, t))
        by[mid].append((norm(name), won, op, pre))
    out = []
    for mid, day, t in order:
        rs = by[mid]
        if len(rs) != 2 or sum(r[1] for r in rs) != 1 or rs[0][0] == rs[1][0]:
            continue
        out.append({"id": mid, "day": day, "p": [r[0] for r in rs], "won": [r[1] for r in rs],
                    "open": [r[2] for r in rs], "pre": [r[3] for r in rs]})
    return out


def market_prob(prices) -> float | None:
    """Player 0's chance from a pair of prices, overround removed. None if either is missing."""
    if not prices[0] or not prices[1]:
        return None
    a, b = 1 / prices[0], 1 / prices[1]
    return a / (a + b)


def elo_pass(ms, k: float) -> list[dict]:
    """Walk through matches in order; attach pre-match Elo prob + match counts. Ratings start at 1500."""
    rating, n = defaultdict(lambda: 1500.0), defaultdict(int)
    out = []
    for m in ms:
        a, b = m["p"]
        diff = rating[a] - rating[b]
        pe = 1 / (1 + 10 ** (-diff / 400))
        out.append({**m, "elo": pe, "diff": diff, "n": (n[a], n[b])})
        s = m["won"][0]
        rating[a] += k * (s - pe)
        rating[b] -= k * (s - pe)
        n[a] += 1
        n[b] += 1
    return out


def _ll(p, y):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def blend(m, a, b) -> float | None:
    pm = market_prob(m["open"])
    if pm is None:
        return None
    return 1 / (1 + math.exp(-(a * _logit(pm) + b * m["diff"] / 400 * math.log(10))))


def fit(ms) -> dict:
    """K by Elo log loss on train (rated pairs only); then a, b for the blend by a coarse grid on train."""
    best_k = min(KS, key=lambda k: _avg_ll([(r["elo"], r["won"][0]) for r in elo_pass(ms, k)
                                           if r["day"] < SPLIT and min(r["n"]) >= MIN_MATCHES]))
    rated = [r for r in elo_pass(ms, best_k) if r["day"] < SPLIT and min(r["n"]) >= MIN_MATCHES
             and market_prob(r["open"]) is not None]
    grid = [(a / 10, b / 20) for a in range(6, 13) for b in range(0, 11)]
    a, b = min(grid, key=lambda ab: _avg_ll([(blend(r, *ab), r["won"][0]) for r in rated])) if rated else (1.0, 0.0)
    return {"k": best_k, "a": a, "b": b, "train_n": len(rated)}


def _avg_ll(pairs):
    pairs = [(p, y) for p, y in pairs if p is not None]
    return sum(_ll(p, y) for p, y in pairs) / len(pairs) if pairs else 9.9


def _bucket(price):
    return round(math.log(price), 1)


def report(ms) -> str:
    if not ms:
        return "No darts matches yet - run dartsbfdl first."
    days = [m["day"] for m in ms]
    out = [f"DARTS ELO (Betfair results only) · {len(ms)} matches {min(days)} to {max(days)} · train < {SPLIT}"]
    if not any(d < SPLIT for d in days) or not any(d >= SPLIT for d in days):
        return "\n".join(out + [f"Need matches both before and after {SPLIT} - wait for the download."])
    f = fit(ms)
    out.append(f"fitted on train: K={f['k']} · blend a={f['a']:.1f} (weight on opening price) "
               f"b={f['b']:.2f} (weight on Elo; 0 = Elo adds nothing) · {f['train_n']} train matches")
    rows = [r for r in elo_pass(ms, f["k"]) if min(r["n"]) >= MIN_MATCHES]
    test = [r for r in rows if r["day"] >= SPLIT]
    if len(test) < 1000:
        out.append(f"⚠ only {len(test)} rated test matches - small sample.")

    # accuracy vs the market (lower log loss = better)
    out += ["", "LOG LOSS on test matches (lower = better; the market should be hard to beat)"]
    both = [r for r in test if market_prob(r["open"]) and market_prob(r["pre"])]
    for label, fn in (("market opening", lambda r: market_prob(r["open"])),
                      ("market last pre-play", lambda r: market_prob(r["pre"])),
                      ("Elo alone", lambda r: r["elo"]), ("blend (open + Elo)", lambda r: blend(r, f["a"], f["b"]))):
        out.append(f"  {label:22} {_avg_ll([(fn(r), r['won'][0]) for r in both]):.4f}  (n {len(both)})")

    # all-runner win rate by price bucket (test period) for 'vs same price'
    for when in ("open", "pre"):
        base = defaultdict(lambda: [0, 0])
        for r in test:
            for i in (0, 1):
                if r[when][i]:
                    base[_bucket(r[when][i])][0] += r["won"][i]
                    base[_bucket(r[when][i])][1] += 1
        for model in ("elo", "blend"):
            picks = defaultdict(list)
            for r in test:
                p0 = r["elo"] if model == "elo" else blend(r, f["a"], f["b"])
                if p0 is None:
                    continue
                for i, pi in ((0, p0), (1, 1 - p0)):
                    price = r[when][i]
                    if price and 1.01 <= price <= 50 and price >= EDGE / pi:
                        picks[r["day"][:4]].append((price, r["won"][i]))
            out += ["", f"BETS: {model} vs Betfair {'OPENING' if when == 'open' else 'LAST PRE-PLAY'} price "
                        f"(back when price >= {EDGE:.2f} x our fair price)"]
            for y in sorted(picks) + ["ALL"]:
                ps = [x for v in picks.values() for x in v] if y == "ALL" else picks[y]
                out.append(_line(y, ps, base))
    return "\n".join(out)


def _line(label, bets, base) -> str:
    n = len(bets)
    if not n:
        return f"  {label:5} no bets"
    wins = sum(w for _, w in bets)
    pnl = sum((p - 1) * (1 - COMM) if w else -1 for p, w in bets)
    exp = sum(1 / p for p, _ in bets)
    var = sum((1 / p) * (1 - 1 / p) for p, _ in bets)
    same = sum(base[_bucket(p)][0] / base[_bucket(p)][1] for p, _ in bets if base[_bucket(p)][1])
    return (f"  {label:5} n{n:<6} wins {wins:<5} ROI {pnl / n:+6.1%} A/E {wins / exp:.2f} "
            f"vs same price {wins / same if same else 0:.2f} z {(wins - exp) / math.sqrt(var) if var else 0:+.1f}")


def run(db) -> str:
    return report(matches(db))
