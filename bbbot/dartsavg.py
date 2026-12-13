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
# finishing skill: matches won beyond what the match's own averages implied (a 4-point gap in a match ~ 73%)
IN_MATCH_SLOPE = 0.25
FIN_HALF_LIFE = 40
FIN_PRIOR_N = 10
# form trend: recent average (half-life TREND_SHORT matches) minus long-run (TREND_LONG), once TREND_MIN matches
TREND_SHORT = 3
TREND_LONG = 40
TREND_MIN = 15
PRIOR_AVG = 85.0
PRIOR_N = 3
MIN_AVG_MATCHES = 5
CAP = 10.0
PRE_EDGE = 1.05  # the last pre-play price is sharper: a 5% gap there is worth as much as 10% at the open


def _mc_rows(db):
    from .dartsmc import ensure
    ensure(db)
    return db.execute("""SELECT day, p1_name, p1_avg, p2_name, p2_avg, winner FROM mc_match
                         WHERE p1_avg IS NOT NULL AND p2_avg IS NOT NULL AND winner > 0 ORDER BY day""").fetchall()


TWIN_DAYS = 2


def _twins(ms):
    """pair (frozenset of names) -> Betfair days that pair played."""
    idx = defaultdict(list)
    for m in ms:
        if "p" in m and len(m["p"]) == 2 and m["p"][0] != m["p"][1]:
            idx[frozenset(m["p"])].append(m["day"])
    return idx


def _mc_key(r, lag, twins) -> str:
    from datetime import date as _d
    day = _shift(r[0], lag)
    days = twins.get(frozenset((norm(r[1]), norm(r[3]))))
    if days:
        mc = _d.fromisoformat(r[0])
        later = [d for d in days if 0 <= (_d.fromisoformat(d) - mc).days <= TWIN_DAYS]
        if later:
            day = max(day, max(later))
    return day


def _shift(day: str, lag: int) -> str:
    from datetime import date as _d, timedelta as _td
    return (_d.fromisoformat(day) + _td(days=lag)).isoformat() if lag else day


def attach_ratings(ms, mc_rows, half_life=HALF_LIFE, prior=PRIOR_AVG, prior_n=PRIOR_N,
                   fin_hl=None, fin_prior_n=None, slope=None, lag: int = 0):
    """For every Betfair match add 'ar' (both players' average ratings) and 'an' (their counts of rated matches),
    using only Mastercaller matches on EARLIER days. Events run in date order; on a day, Betfair matches are
    priced before that day's Mastercaller results are added."""
    decay = 0.5 ** (1 / half_life)
    s, w, n = defaultdict(float), defaultdict(float), defaultdict(int)
    fs, fw = defaultdict(float), defaultdict(float)  # finishing: won minus what the match averages said
    fin_hl = FIN_HALF_LIFE if fin_hl is None else fin_hl
    fin_prior_n = FIN_PRIOR_N if fin_prior_n is None else fin_prior_n
    slope = IN_MATCH_SLOPE if slope is None else slope
    fdecay = 0.5 ** (1 / fin_hl)
    ts, tw, lgs, lgw = (defaultdict(float) for _ in range(4))  # form trend: recent vs long-run average
    tdec, ldec = 0.5 ** (1 / TREND_SHORT), 0.5 ** (1 / TREND_LONG)

    def finishing(p):
        return fs[p] / (fw[p] + fin_prior_n)

    def trend(p):
        if n[p] < TREND_MIN or not tw[p] or not lgw[p]:
            return 0.0
        return ts[p] / tw[p] - lgs[p] / lgw[p]

    def rating(p):
        return (s[p] + prior * prior_n) / (w[p] + prior_n)

    # lag: a Mastercaller result only counts from `lag` days after its date (leak check: dates can differ by a day)
    # TWIN GUARD: a Mastercaller record of the SAME pair within TWIN_DAYS of a Betfair match may be that very match
    # dated differently (time zones) - it is held back until after the latest such Betfair match, so a match's own
    # result can never feed its own prediction.
    twins = _twins(ms)
    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(_mc_key(r, lag, twins), 1, j)
                                                              for j, r in enumerate(mc_rows)]
    events.sort()
    out = [dict(m) for m in ms]
    for _, kind, k in events:
        if kind == 0:
            a, b = out[k]["p"]
            out[k]["ar"] = (rating(a), rating(b))
            out[k]["an"] = (n[a], n[b])
            out[k]["fin"] = (finishing(a), finishing(b))
            out[k]["trend"] = (trend(a), trend(b))
        else:
            _, n1, a1, n2, a2 = mc_rows[k][:5]
            win = mc_rows[k][5] if len(mc_rows[k]) > 5 else 0
            p1 = 1 / (1 + math.exp(-slope * (a1 - a2)))  # chance the match averages gave player 1
            for name, avg, res in ((norm(n1), a1, (win == 1) - p1), (norm(n2), a2, (win == 2) - (1 - p1))):
                s[name] = s[name] * decay + avg
                w[name] = w[name] * decay + 1
                n[name] += 1
                ts[name] = ts[name] * tdec + avg
                tw[name] = tw[name] * tdec + 1
                lgs[name] = lgs[name] * ldec + avg
                lgw[name] = lgw[name] * ldec + 1
                if win:
                    fs[name] = fs[name] * fdecay + res
                    fw[name] = fw[name] * fdecay + 1
    return out


def _p(m, a, b, e, g=0.0, c_only=None, price="open"):
    """Our chance for player 0. c_only: averages alone (logistic(c x diff)). g: weight on the finishing gap.
    price='pre': built on the last pre-play price instead of the opening one."""
    diff = m["ar"][0] - m["ar"][1]
    if c_only is not None:
        return 1 / (1 + math.exp(-c_only * diff))
    pm = market_prob(m[price])
    if pm is None:
        return None
    fin = m.get("fin", (0.0, 0.0))
    z = a * _logit(pm) + b * diff + e * m["elo_diff"] / 400 * math.log(10) + g * (fin[0] - fin[1])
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
    grid_g = [x / 2 for x in range(0, 11)]
    g4 = min(grid_g, key=lambda g: ll(lambda m: _p(m, a3, b3, e3, g), withm))
    withpre = [m for m in withm if market_prob(m["pre"]) is not None]
    a5, g5 = min(((a, g) for a in grid_a for g in grid_g),
                 key=lambda t: ll(lambda m: _p(m, t[0], 0, 0, t[1], price="pre"), withpre))
    return {"c": c, "avg": (a2, b2, 0.0), "triple": (a3, b3, e3), "quad": (a3, b3, e3, g4),
            "pre_fin": (a5, g5), "train_n": len(withm)}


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


def prepare_base(db):
    """Elo-tagged Betfair matches with names mapped onto Mastercaller spellings + the Mastercaller rows, so the
    sweep can re-attach ratings under different settings without redoing the slow parts."""
    from .dartself import name_map
    ms = matches(db)
    if not ms:
        return None, None
    ef = elo_fit(ms)
    rows = elo_pass(ms, ef["k"])
    for r in rows:
        r["elo_diff"] = r["diff"]
    mc = _mc_rows(db)
    nm = name_map({p for r in rows for p in r["p"]}, {norm(x) for r in mc for x in (r[1], r[3])})
    for r in rows:
        r["p"] = [nm.get(p, p) for p in r["p"]]
    return rows, mc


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
    out.append(f"finishing skill (won beyond own match averages): weight on top of triple g={f['quad'][3]:.1f} · "
               f"on top of the LAST pre-play price alone g={f['pre_fin'][1]:.1f} (a={f['pre_fin'][0]:.1f})  "
               f"(0 = finishing adds nothing)")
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
        "quad (+finishing)": lambda m: _p(m, *f["quad"]),
        "last price + finishing": lambda m: _p(m, f["pre_fin"][0], 0, 0, f["pre_fin"][1], price="pre"),
    }
    out += ["", "LOG LOSS on test matches (lower = better)"]
    for label, fn in models.items():
        out.append(f"  {label:24} {_avg_ll([(fn(m), m['won'][0]) for m in test]):.4f}  (n {len(test)})")

    bases = {w: defaultdict(lambda: [0, 0]) for w in ("open", "pre")}
    for m in test:
        for w in ("open", "pre"):
            for i in (0, 1):
                bases[w][_bucket(m[w][i])][0] += m["won"][i]
                bases[w][_bucket(m[w][i])][1] += 1
    for label in ("averages alone", "avg-blend (open+avg)", "triple (open+avg+Elo)", "quad (+finishing)",
                  "last price + finishing"):
        when = "pre" if label.startswith("last price") else "open"
        picks, at_pre = defaultdict(list), []
        for m in test:
            p0 = models[label](m)
            for i, pi in ((0, p0), (1, 1 - p0)):
                price = m[when][i]
                if price and 1.01 <= price <= CAP and price >= (EDGE if when == "open" else PRE_EDGE) / pi:
                    picks[m["day"][:4]].append((price, m["won"][i]))
                    if m["pre"][i]:
                        at_pre.append((m["pre"][i], m["won"][i]))
        edge_txt = f">= {EDGE:.2f} x our price" if when == "open" else f">= {PRE_EDGE:.2f} x our price"
        out += ["", f"BETS: {label} vs {'OPENING' if when == 'open' else 'LAST PRE-PLAY'} price ({edge_txt}, "
                    f"max {CAP:.0f})"]
        for y in sorted(picks) + ["ALL"]:
            ps = [x for v in picks.values() for x in v] if y == "ALL" else picks[y]
            out.append(_line(y, ps, bases[when]))
        out.append(_line("@pre", at_pre, defaultdict(lambda: [0, 0])).replace(" vs same price 0.00", "")
                   + "   <- same picks at the last pre-play price")
    return "\n".join(out)


def run(db) -> str:
    rows, _ = prepare(db)
    return report(rows) if rows else "No darts matches yet - run dartsbfdl first."


# ---------------------------------------------------------------- robustness sweep: last price + finishing

FIN_EDGES = (1.03, 1.05, 1.08, 1.12)


def fit_pre_fin(rows, split):
    """a (weight on the last pre-play price) and g (weight on the finishing gap), fitted on train only."""
    train = [m for m in rows if m["day"] < split and _ok(m) and market_prob(m["pre"]) is not None]
    grid_a = [x / 10 for x in range(6, 13)]
    grid_g = [x / 2 for x in range(0, 11)]
    a, g = min(((a, g) for a in grid_a for g in grid_g),
               key=lambda t: _avg_ll([(_p(m, t[0], 0, 0, t[1], price="pre"), m["won"][0]) for m in train]))
    return a, g, len(train)


def _pre_bets(test, a, g, edge, cap=CAP, band=None):
    out = []
    for m in test:
        p0 = _p(m, a, 0, 0, g, price="pre")
        for i, pi in ((0, p0), (1, 1 - p0)):
            price = m["pre"][i]
            if not price or not (1.01 <= price <= cap) or price < edge / pi:
                continue
            if band and not (band[0] <= price < band[1]):
                continue
            out.append((m["day"], price, m["won"][i]))
    return out


def _stat(bets):
    from .dartsmkt import COMM
    n = len(bets)
    if not n:
        return None
    wins = sum(b[2] for b in bets)
    exp = sum(1 / b[1] for b in bets)
    var = sum((1 / b[1]) * (1 - 1 / b[1]) for b in bets)
    pnl = sum((b[1] - 1) * (1 - COMM) if b[2] else -1 for b in bets)
    return n, pnl / n, wins / exp, (wins - exp) / math.sqrt(var) if var else 0.0


def fin_sweep(rows, mc) -> str:
    """Same 'last price + finishing' rule under many settings. A real edge holds across most of them and in every
    test year. Each line: fitted g (0 = finishing adds nothing), log-loss gain over the last price on test
    (+ = better than the market), then bets at several edges with per-year A/E."""
    out = ["DARTS 'LAST PRICE + FINISHING' - ROBUSTNESS SWEEP",
           "hl = finishing look-back (matches, half-life) · trust = matches before it counts fully · "
           "slope = how much a match-average gap is worth", ""]
    settings = [(hl, pn, 0.25) for hl in (20, 40, 80) for pn in (5, 10, 20)] + [(40, 10, 0.15), (40, 10, 0.40)]
    default = None
    for hl, pn, sl in settings:
        r2 = attach_ratings(rows, mc, fin_hl=hl, fin_prior_n=pn, slope=sl)
        for split in ("2023-01-01", "2024-01-01"):
            a, g, ntr = fit_pre_fin(r2, split)
            test = [m for m in r2 if m["day"] >= split and _ok(m) and market_prob(m["pre"])]
            gain = (_avg_ll([(market_prob(m["pre"]), m["won"][0]) for m in test])
                    - _avg_ll([(_p(m, a, 0, 0, g, price="pre"), m["won"][0]) for m in test]))
            out.append(f"hl {hl:2} trust {pn:2} slope {sl:.2f} · split {split[:4]} · g={g:.1f} a={a:.1f} · "
                       f"log-loss gain vs last price {gain:+.4f} (test n {len(test)})")
            for edge in FIN_EDGES:
                bets = _pre_bets(test, a, g, edge)
                st = _stat(bets)
                if not st:
                    out.append(f"    edge {edge:.2f}: no bets")
                    continue
                years = sorted({b[0][:4] for b in bets})
                per = " ".join(f"{y[2:]}:{_stat([b for b in bets if b[0].startswith(y)])[2]:.2f}" for y in years)
                out.append(f"    edge {edge:.2f}: n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f} | {per}")
            if (hl, pn, sl, split) == (FIN_HALF_LIFE, FIN_PRIOR_N, IN_MATCH_SLOPE, "2024-01-01"):
                default = (test, a, g)
        out.append("")
    if default:
        test, a, g = default
        out.append("DEFAULT SETTING (hl 40, trust 10, slope 0.25, split 2024) at edge 1.05 - BY PRICE BAND")
        for band in ((1.01, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 10.01)):
            st = _stat(_pre_bets(test, a, g, 1.05, band=band))
            if st:
                out.append(f"    {band[0]:.2f}-{band[1]:.2f}: n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f}")
    return "\n".join(out)


def run_sweep(db) -> str:
    rows, mc = prepare_base(db)
    return fin_sweep(rows, mc) if rows else "No darts matches yet - run dartsbfdl first."


# ---------------------------------------------------------------- last price + finishing + form trend

def _p3(m, a, g, h):
    """Last pre-play price, adjusted for the finishing gap (g) and the form-trend gap (h, per point of average)."""
    pm = market_prob(m["pre"])
    if pm is None:
        return None
    fin, tr = m.get("fin", (0.0, 0.0)), m.get("trend", (0.0, 0.0))
    z = a * _logit(pm) + g * (fin[0] - fin[1]) + h * (tr[0] - tr[1])
    return 1 / (1 + math.exp(-z))


def _fit3(rows, split):
    train = [m for m in rows if m["day"] < split and _ok(m) and market_prob(m["pre"]) is not None]
    best = None
    for a in [x / 10 for x in range(8, 13)]:
        for g in [x / 2 for x in range(0, 9)]:
            for h in [x / 100 for x in range(0, 13)]:
                ll = _avg_ll([(_p3(m, a, g, h), m["won"][0]) for m in train])
                if best is None or ll < best[0]:
                    best = (ll, a, g, h)
    return best[1:]


def combo_report(rows, mc, lag: int = 0) -> str:
    """Do finishing and form trend add together? Fitted on train only; tested at the LAST pre-play price."""
    out = ["DARTS - LAST PRICE + FINISHING + FORM TREND (fitted on train, bets vs the LAST pre-play price)",
           f"finishing look-back {FIN_HALF_LIFE} (sweep favourite: 20) · trend = recent ({TREND_SHORT}) minus "
           f"long-run ({TREND_LONG}) average", ""]
    if lag:
        out.insert(1, f"LEAK CHECK: Mastercaller results only count {lag}+ days after their date")
    r2 = attach_ratings(rows, mc, fin_hl=20, fin_prior_n=10, lag=lag)
    for split in ("2023-01-01", "2024-01-01"):
        test = [m for m in r2 if m["day"] >= split and _ok(m) and market_prob(m["pre"])]
        base_ll = _avg_ll([(market_prob(m["pre"]), m["won"][0]) for m in test])
        a2, g2, _ = fit_pre_fin(r2, split)
        a3, g3, h3 = _fit3(r2, split)
        a4, _, h4 = _fit3([dict(m, fin=(0.0, 0.0)) for m in r2], split)
        models = {"finishing only": lambda m: _p(m, a2, 0, 0, g2, price="pre"),
                  "trend only": lambda m: _p3(m, a4, 0, h4),
                  "finishing + trend": lambda m: _p3(m, a3, g3, h3)}
        out.append(f"split {split[:4]} (test n {len(test)}): fitted finishing-only g={g2:.1f} · trend-only "
                   f"h={h4:.2f} · both g={g3:.1f} h={h3:.2f}  (0 = adds nothing)")
        for label, fn in models.items():
            gain = base_ll - _avg_ll([(fn(m), m["won"][0]) for m in test])
            out.append(f"  {label:18} log-loss gain vs last price {gain:+.4f}")
            for edge in (1.03, 1.05, 1.08):
                bets = []
                for m in test:
                    p0 = fn(m)
                    for i, pi in ((0, p0), (1, 1 - p0)):
                        price = m["pre"][i]
                        if price and 1.01 <= price <= CAP and price >= edge / pi:
                            bets.append((m["day"], price, m["won"][i]))
                st = _stat(bets)
                if not st:
                    continue
                years = sorted({b[0][:4] for b in bets})
                per = " ".join(f"{y[2:]}:{_stat([b for b in bets if b[0].startswith(y)])[2]:.2f}" for y in years)
                out.append(f"    edge {edge:.2f}: n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f} | {per}")
        out.append("")
    # the plain rule, every year
    out.append("PLAIN RULE: back the player whose trend is 4+ points better than his opponent's, at the last price")
    bets = [(m["day"], m["pre"][i], m["won"][i]) for m in r2 for i in (0, 1)
            if m["pre"][i] and 1.01 <= m["pre"][i] <= CAP and m["trend"][0] and m["trend"][1]
            and m["trend"][i] - m["trend"][1 - i] >= 4]
    for y in sorted({b[0][:4] for b in bets}) + ["ALL"]:
        st = _stat(bets if y == "ALL" else [b for b in bets if b[0].startswith(y)])
        if st:
            out.append(f"  {y:4} n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f}")
    return "\n".join(out)


def run_combo(db, lag: int = 0) -> str:
    rows, mc = prepare_base(db)
    return combo_report(rows, mc, lag) if rows else "No darts matches yet - run dartsbfdl first."
