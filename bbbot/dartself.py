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


_FOLD = str.maketrans({"ł": "l", "Ł": "l", "ø": "o", "Ø": "o", "đ": "d", "Đ": "d", "ß": "ss", "æ": "ae",
                       "Æ": "ae", "œ": "oe", "ı": "i", "þ": "th", "ð": "d"})
_SUFFIX = re.compile(r"\b(mbe|obe|jr|jnr|sr|snr)\b")


def norm(name: str) -> str:
    """'Sebastian Białecki' -> 'sebastian bialecki', 'Kai-Fan Leung' -> 'kai fan leung', 'Trina Gulliver MBE' ->
    'trina gulliver', "O'Connor" -> 'oconnor'. Accents folded, not dropped."""
    import unicodedata
    # Statorium tags same-name players with a country: 'Michael Smith-ENG', 'Jeff Smith-HAM' -> drop the tag
    name = re.sub(r"\s*-\s*[A-Z]{3}\s*$", "", (name or "").strip())
    s = unicodedata.normalize("NFKD", name.translate(_FOLD))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[-_./]", " ", s).replace("'", "").replace("’", "")
    s = _SUFFIX.sub(" ", re.sub(r"[^a-z ]", "", s))
    return re.sub(r"\s+", " ", s).strip()


def _key(n: str) -> tuple[str, str] | None:
    parts = n.split()
    return (parts[0][0], parts[-1]) if len(parts) >= 2 else None


def name_map(names: set[str], targets: set[str]) -> dict[str, str]:
    """Betfair name -> Mastercaller name (both already norm()'d). Exact first; otherwise first initial + surname
    ('rob owen' / 'robert owen', 'martin thomas' / 'martin c thomas') - only when that points to ONE target name."""
    by_key = defaultdict(set)
    for t in targets:
        k = _key(t)
        if k:
            by_key[k].add(t)
    out = {}
    for n in names:
        if n in targets:
            out[n] = n
            continue
        cands = by_key.get(_key(n) or ("", ""), set())
        if len(cands) == 1:
            out[n] = next(iter(cands))
    return out


def matches(db) -> list[dict]:
    """One dict per match, time order, both runners with prices."""
    sql = """SELECT m.market_id, m.day, COALESCE(m.inplay_at, m.sched), r.name, r.won, r.open, r.pre,
                    r.am10, r.open_at, r.ticks
             FROM dbf m JOIN dbf_run r USING (market_id)
             WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'
               AND m.day >= '2019-01-01' AND m.day <= date('now')
               AND m.market_id NOT IN (SELECT market_id FROM dbf_run WHERE won=-1)
             ORDER BY 3, 1, r.sel"""
    by = defaultdict(list)
    order = []
    for mid, day, t, name, won, op, pre, am10, open_at, ticks in db.execute(sql):
        if mid not in by:
            order.append((mid, day, t))
        by[mid].append((norm(name), won, op, pre, am10, _hours(open_at, t), ticks or 0))
    out = []
    for mid, day, t in order:
        rs = by[mid]
        if len(rs) != 2 or sum(r[1] for r in rs) != 1 or rs[0][0] == rs[1][0]:
            continue
        out.append({"id": mid, "day": day, "p": [r[0] for r in rs], "won": [r[1] for r in rs],
                    "open": [r[2] for r in rs], "pre": [r[3] for r in rs], "am10": [r[4] for r in rs],
                    "open_h": [r[5] for r in rs], "ticks": [r[6] for r in rs]})
    return out


def _hours(a, b):
    """Hours from a to b (ISO strings), None if either is missing."""
    from datetime import datetime
    try:
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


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


def fit(ms, split: str = SPLIT, min_m: int = MIN_MATCHES) -> dict:
    """K by Elo log loss on train (rated pairs only); then a, b for the blend by a coarse grid on train."""
    best_k = min(KS, key=lambda k: _avg_ll([(r["elo"], r["won"][0]) for r in elo_pass(ms, k)
                                           if r["day"] < split and min(r["n"]) >= min_m]))
    rated = [r for r in elo_pass(ms, best_k) if r["day"] < split and min(r["n"]) >= min_m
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
    blend_open_picks = []
    for when in ("open", "am10", "pre"):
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
                        if model == "blend" and when == "open":
                            blend_open_picks.append((r, i, price))
            label = {"open": "OPENING", "am10": "10AM", "pre": "LAST PRE-PLAY"}[when]
            out += ["", f"BETS: {model} vs Betfair {label} price (back when price >= {EDGE:.2f} x our fair price)"]
            for y in sorted(picks) + ["ALL"]:
                ps = [x for v in picks.values() for x in v] if y == "ALL" else picks[y]
                out.append(_line(y, ps, base))
    out += _dissect(blend_open_picks, f)
    return "\n".join(out)


def _dissect(picks, f) -> list[str]:
    """Where do the blend-vs-OPENING bets come from? If the edge lives only in stale, thin first trades
    (one small bet a day early) it isn't real money. Same bets, split up; 'base' = all test runners."""
    if not picks:
        return []
    out = ["", "BLEND vs OPENING - WHERE THE BETS COME FROM (same bets as above, split)"]

    def show(label, sel):
        bets = [(price, r["won"][i]) for r, i, price in sel]
        out.append(_line(label[:22].ljust(22), bets, defaultdict(lambda: [0, 0])).replace(" vs same price 0.00", ""))

    for lo, hi in ((1.01, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 10.0), (10.0, 51.0)):
        sel = [x for x in picks if lo <= x[2] < hi]
        if sel:
            show(f"open {lo:.2f}-{hi:.2f}", sel)
    for lo, hi, lab in ((None, 3, "opened <3h before off"), (3, 12, "opened 3-12h before"),
                        (12, 36, "opened 12-36h before"), (36, 1e9, "opened 36h+ before")):
        sel = [x for x in picks if x[0]["open_h"][x[1]] is not None
               and (lo is None or x[0]["open_h"][x[1]] >= lo) and x[0]["open_h"][x[1]] < hi]
        if sel:
            show(lab, sel)
    for lo, hi, lab in ((0, 5, "<5 pre-play trades"), (5, 15, "5-14 trades"), (15, 10 ** 6, "15+ trades")):
        sel = [x for x in picks if lo <= x[0]["ticks"][x[1]] < hi]
        if sel:
            show(lab, sel)
    held = [x for x in picks if x[0]["am10"][x[1]] and x[0]["am10"][x[1]] >= x[2] * 0.95]
    gone = [x for x in picks if x[0]["am10"][x[1]] and x[0]["am10"][x[1]] < x[2] * 0.95]
    if held:
        show("still ~there at 10am", held)
        out.append("    (same bets settled at the 10am price instead:)")
        out.append(_line("  @10am price".ljust(22), [(r["am10"][i], r["won"][i]) for r, i, _ in held],
                         defaultdict(lambda: [0, 0])).replace(" vs same price 0.00", ""))
    if gone:
        show("gone by 10am (-5%+)", gone)
    out.append(_line("  ALL @ last pre-play".ljust(22), [(r["pre"][i], r["won"][i]) for r, i, _ in picks
                                                        if r["pre"][i]], defaultdict(lambda: [0, 0]))
               .replace(" vs same price 0.00", ""))
    return out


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


# ---------------------------------------------------------------- robustness sweep

def blend_open_bets(rows, f, split, min_m, edge, cap) -> list[tuple]:
    """Blend-vs-OPENING bets on test matches: (day, open price, won, last pre-play price)."""
    out = []
    for r in rows:
        if r["day"] < split or min(r["n"]) < min_m:
            continue
        p0 = blend(r, f["a"], f["b"])
        if p0 is None:
            continue
        for i, pi in ((0, p0), (1, 1 - p0)):
            price = r["open"][i]
            if price and 1.01 <= price <= cap and price >= edge / pi:
                out.append((r["day"], price, r["won"][i], r["pre"][i]))
    return out


def _sum(bets) -> dict:
    n = len(bets)
    if not n:
        return {"n": 0}
    wins = sum(b[2] for b in bets)
    pnl = sum((b[1] - 1) * (1 - COMM) if b[2] else -1 for b in bets)
    exp = sum(1 / b[1] for b in bets)
    var = sum((1 / b[1]) * (1 - 1 / b[1]) for b in bets)
    pre = [b for b in bets if b[3]]
    return {"n": n, "roi": pnl / n, "ae": wins / exp, "z": (wins - exp) / math.sqrt(var) if var else 0.0,
            "ae_pre": sum(b[2] for b in pre) / sum(1 / b[3] for b in pre) if pre else 0.0}


def sweep(ms) -> str:
    """Same blend-vs-opening rule under many settings. A real edge holds across most of them and in every test
    year; one lucky combination doesn't. Each row: all test bets, then A/E per test year, then 'A/E@pre' = the
    same picks judged against the last pre-play price (>1 = they beat even the closing market)."""
    out = ["DARTS BLEND vs OPENING - ROBUSTNESS SWEEP",
           "split = first test day (model fitted only before it) · min = rated matches each player needs ·",
           "edge = opening price must be >= edge x our fair price · cap = max price backed", ""]
    for split in ("2023-01-01", "2024-01-01"):
        for min_m in (10, 20, 40):
            f = fit(ms, split, min_m)
            rows = elo_pass(ms, f["k"])
            out.append(f"split {split[:4]} · min {min_m} · fitted K={f['k']} a={f['a']:.1f} b={f['b']:.2f}")
            for cap in (10.0, 50.0):
                for edge in (1.05, 1.10, 1.15, 1.20, 1.30):
                    if cap == 50.0 and edge != 1.10:
                        continue
                    bets = blend_open_bets(rows, f, split, min_m, edge, cap)
                    t = _sum(bets)
                    if not t["n"]:
                        out.append(f"  edge {edge:.2f} cap {cap:.0f}: no bets")
                        continue
                    years = sorted({b[0][:4] for b in bets})
                    per = " ".join(f"{y[2:]}:{_sum([b for b in bets if b[0].startswith(y)])['ae']:.2f}"
                                   for y in years)
                    out.append(f"  edge {edge:.2f} cap {cap:2.0f}: n{t['n']:<5} ROI {t['roi']:+6.1%} A/E {t['ae']:.2f} "
                               f"z {t['z']:+.1f} A/E@pre {t['ae_pre']:.2f} | {per}")
            out.append("")
    return "\n".join(out)
