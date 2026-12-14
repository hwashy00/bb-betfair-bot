"""Darts: does REAL checkout % (Statorium) beat our finishing guess (Mastercaller: won beyond averages)?

For every Betfair match, each player's recent checkout accuracy and 180s per leg from Statorium matches on EARLIER
days (weighted towards recent: half-life CO_HL matches; needs CO_MIN matches). Twin guard: a Statorium record of
the same pair within 2 days of the Betfair match (possibly that very match) is held back until after it.

Models, fitted on train (before the split) and tested after it, against the LAST pre-play price:
  live      last price + finishing guess + form trend      (what the paper test runs now)
  checkout  last price + checkout-% gap
  all       last price + finishing guess + form trend + checkout-% gap
Only Betfair matches where both players have CO_MIN+ Statorium matches are used (mostly PDC events; MODUS
players won't have Statorium history)."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta

from .dartsavg import CAP, _ok, _stat, attach_ratings, prepare_base
from .dartself import _avg_ll, _logit, market_prob, name_map, norm

CO_HL = 20
CO_MIN = 10
TWIN_DAYS = 2
FIN_HL, FIN_TRUST = 20, 10


def _st_rows(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, home, away, coacc_h, coacc_a, s180_h, s180_a, score_h, score_a FROM st_match
                         WHERE coacc_h IS NOT NULL AND coacc_a IS NOT NULL AND day != '' ORDER BY day""").fetchall()


def attach_checkout(ms, st_rows):
    """Adds m['co'] = (checkout % A, B) and m['co_n'] = (counts) from earlier Statorium matches (twin-guarded)."""
    dec = 0.5 ** (1 / CO_HL)
    cs, cw, n = defaultdict(float), defaultdict(float), defaultdict(int)
    pairs = defaultdict(list)
    for m in ms:
        pairs[frozenset(m["p"])].append(m["day"])

    def key(r):
        day = r[0]
        days = pairs.get(frozenset((norm(r[1]), norm(r[2]))))
        if days:
            d0 = date.fromisoformat(r[0])
            later = [d for d in days if 0 <= (date.fromisoformat(d) - d0).days <= TWIN_DAYS]
            if later:
                day = max(day, max(later))
        return day

    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(key(r), 1, j) for j, r in enumerate(st_rows)]
    events.sort()
    out = [dict(m) for m in ms]
    for _, kind, k in events:
        if kind == 0:
            a, b = out[k]["p"]
            out[k]["co"] = tuple(cs[p] / cw[p] if cw[p] else None for p in (a, b))
            out[k]["co_n"] = (n[a], n[b])
        else:
            _, h, aw, ch, ca = st_rows[k][:5]
            for name, v in ((norm(h), ch), (norm(aw), ca)):
                cs[name] = cs[name] * dec + v
                cw[name] = cw[name] * dec + 1
                n[name] += 1
    return out


def _p(m, a, g, h, k):
    pm = market_prob(m["pre"])
    if pm is None:
        return None
    fin, tr = m.get("fin", (0.0, 0.0)), m.get("trend", (0.0, 0.0))
    co = (m["co"][0] - m["co"][1]) / 10 if m["co"][0] is not None and m["co"][1] is not None else 0.0
    return 1 / (1 + math.exp(-(a * _logit(pm) + g * (fin[0] - fin[1]) + h * (tr[0] - tr[1]) + k * co)))


def _fit(train, grid):
    best = None
    for params in grid:
        ll = _avg_ll([(_p(m, *params), m["won"][0]) for m in train])
        if best is None or ll < best[0]:
            best = (ll, params)
    return best[1]


def report(rows) -> str:
    use = [m for m in rows if _ok(m) and min(m["co_n"]) >= CO_MIN and market_prob(m["pre"])]
    out = ["DARTS - REAL CHECKOUT % (Statorium) v OUR FINISHING GUESS · bets vs the LAST pre-play price",
           f"Betfair matches where both players have {CO_MIN}+ earlier Statorium matches: {len(use)}", ""]
    A = [x / 10 for x in range(8, 13)]
    G = [x / 4 for x in range(0, 9)]
    H = [x / 100 for x in range(0, 5)]
    K = [x / 10 for x in range(0, 16)]
    for split in ("2023-01-01", "2024-01-01"):
        train = [m for m in use if m["day"] < split]
        test = [m for m in use if m["day"] >= split]
        if len(train) < 300 or len(test) < 300:
            out.append(f"split {split[:4]}: too few matches (train {len(train)}, test {len(test)})")
            continue
        live = _fit(train, [(a, g, h, 0.0) for a in A for g in G for h in H])
        co = _fit(train, [(a, 0.0, 0.0, k) for a in A for k in K])
        both = _fit(train, [(live[0], live[1], live[2], k) for k in K])
        base = _avg_ll([(market_prob(m["pre"]), m["won"][0]) for m in test])
        out.append(f"split {split[:4]} · train {len(train)} · test {len(test)} · fitted: live g={live[1]:.2f} "
                   f"h={live[2]:.2f} · checkout k={co[3]:.1f} (per 10 points) · all: k={both[3]:.1f} on top of live")
        for label, prm in (("live (guess + trend)", live), ("checkout %", co), ("all", both)):
            gain = base - _avg_ll([(_p(m, *prm), m["won"][0]) for m in test])
            out.append(f"  {label:20} log-loss gain vs last price {gain:+.4f}")
            for edge in (1.03, 1.05, 1.08):
                bets = []
                for m in test:
                    p0 = _p(m, *prm)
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
    # plain look: back the player whose checkout % is 5+ points better, at the last price
    plain = [(m["day"], m["pre"][i], m["won"][i]) for m in use for i in (0, 1)
             if m["co"][i] - m["co"][1 - i] >= 5 and m["pre"][i] and 1.01 <= m["pre"][i] <= CAP]
    out.append("PLAIN RULE: back the player whose recent checkout % is 5+ points better, at the last price")
    for y in sorted({b[0][:4] for b in plain}) + ["ALL"]:
        st = _stat(plain if y == "ALL" else [b for b in plain if b[0].startswith(y)])
        if st:
            out.append(f"  {y:4} n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f}")
    return "\n".join(out)


def prepare(db):
    rows, mc = prepare_base(db)
    if not rows:
        return None
    rows = attach_ratings(rows, mc, fin_hl=FIN_HL, fin_prior_n=FIN_TRUST)
    st = _st_rows(db)
    nm = name_map({p for r in rows for p in r["p"]}, {norm(x) for r in st for x in (r[1], r[2])})
    for r in rows:
        r["p"] = [nm.get(p, p) for p in r["p"]]
    return attach_checkout(rows, st)


def run(db) -> str:
    rows = prepare(db)
    return report(rows) if rows else "No darts matches yet."
