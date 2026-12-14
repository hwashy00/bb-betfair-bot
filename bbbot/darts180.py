"""Darts 180s markets backtest: Betfair historic MOST 180s and TOTAL 180s (dartsbfdl --extra --alltypes) against
our own price from Statorium 180s-per-leg rates.

Our price for a match:
  rate_X   = player X's 180s per leg, Statorium matches on EARLIER days (weighted to recent, half-life RATE_HL
             matches; needs RATE_MIN matches). Twin guard: a record of the same pair within 2 days is held back.
  legs     = expected legs for the format (first to N - N from the Statorium record of that match) given the
             match odds (closer match -> longer). Sets formats are skipped.
  180s     = Poisson(rate_X x legs) for each player, independent.
  most 180s  P(A more), P(tie), P(B more);  total 180s  P(over line).
Bets: back when the Betfair price (last pre-play) >= EDGE x our fair price. Plus the plain market checks: do all
Overs / all Unders / favourites / ties beat their price? (the 'punters love overs' idea)."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date
from math import comb

from .dartsmkt import COMM
from .dartself import norm

RATE_HL = 20
RATE_MIN = 10
TWIN_DAYS = 2
CAP = 15.0


# ---------------------------------------------------------------- maths

def leg_prob(match_p: float, n: int) -> float:
    """Leg-win chance q that gives match_p for 'first to n legs' (alternating throw ignored)."""
    def mp(q):
        return sum(comb(n - 1 + k, k) * q ** n * (1 - q) ** k for k in range(n))
    lo, hi = 0.001, 0.999
    for _ in range(50):
        mid = (lo + hi) / 2
        if mp(mid) < match_p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def expected_legs(q: float, n: int) -> float:
    """Expected legs in 'first to n' with leg-win chance q."""
    e = 0.0
    for k in range(n):  # loser won k legs
        e += (n + k) * comb(n - 1 + k, k) * (q ** n * (1 - q) ** k + (1 - q) ** n * q ** k)
    return e


def _pmf(lam: float, cap: int = 60):
    p, out = math.exp(-lam), []
    for k in range(cap):
        out.append(p)
        p *= lam / (k + 1)
    return out


def most(la: float, lb: float) -> tuple[float, float, float]:
    a, b = _pmf(la), _pmf(lb)
    tie = sum(x * y for x, y in zip(a, b))
    more_a = sum(a[i] * sum(b[:i]) for i in range(len(a)))
    return more_a, tie, max(0.0, 1 - more_a - tie)


def p_over(lam: float, line: float) -> float:
    return 1 - sum(_pmf(lam)[:int(math.floor(line)) + 1])


# ---------------------------------------------------------------- data

def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, home, away, s180_h, s180_a, score_h, score_a, legs FROM st_match
                         WHERE day != '' AND s180_h IS NOT NULL AND s180_a IS NOT NULL ORDER BY day""").fetchall()


def matches_with_markets(db):
    """One dict per Betfair darts event that has a 180s market: players, day, match-odds prices, 180s runners."""
    mo = {}
    for mid, ev, day, name, sel, pre, won in db.execute(
            """SELECT m.market_id, m.event_id, m.day, r.name, r.sel, r.pre, r.won FROM dbf m JOIN dbf_run r USING
               (market_id) WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'"""):
        mo.setdefault(ev, {"day": day, "runners": []})["runners"].append((name, pre, won))
    out = defaultdict(lambda: {"most": [], "total": []})
    # settlement check per market: most 180s = exactly one winner; total 180s = exactly one winner per line
    # (voided / abandoned markets come through with every runner lost, or every runner won)
    ok, ok_total_only = set(), set()
    for mid, n, w in db.execute("""SELECT r.market_id, COUNT(*), SUM(r.won = 1) FROM dbf m JOIN dbf_run r USING
                                   (market_id) WHERE m.market LIKE '%180%' GROUP BY r.market_id"""):
        if w == 1 or (n % 2 == 0 and n >= 4 and w * 2 == n):
            ok.add(mid)
        if w != 1:
            ok_total_only.add(mid)
    for mid, ev, mname, rname, hc, won, opn, pre in db.execute(
            """SELECT m.market_id, m.event_id, m.market, r.name, r.hc, r.won, r.open, r.pre FROM dbf m
               JOIN dbf_run r USING (market_id) WHERE m.market LIKE '%180%' AND r.won IN (0, 1)"""):
        ml = (mname or "").lower()
        if ev not in mo or mid not in ok or "highest checkout" in ml or "win match" in ml:
            continue
        rec = {"market_id": mid, "runner": rname, "hc": hc, "won": won, "open": opn, "pre": pre}
        if ml.startswith("most 180") or ml == "most 180s":
            if mid in ok_total_only:
                continue
            out[ev]["most"].append(rec)
        elif ml.startswith("total 180") or ml.startswith("match total 180"):  # not per-player totals
            out[ev]["total"].append(rec)
    res = []
    for ev, mk in out.items():
        rs = mo[ev]["runners"]
        if len(rs) != 2 or not rs[0][1] or not rs[1][1]:
            continue
        res.append({"event": ev, "day": mo[ev]["day"], "p": [norm(rs[0][0]), norm(rs[1][0])],
                    "names": [rs[0][0], rs[1][0]], "pre": [rs[0][1], rs[1][1]], **mk})
    return res


def attach_rates(ms, st_rows):
    """m['rate'] = 180s per leg for both players (earlier days, twin-guarded), m['rn'] = matches used,
    m['first_to'] = format of this match from its Statorium record (None if not found / sets)."""
    dec = 0.5 ** (1 / RATE_HL)
    s180, legs, n = defaultdict(float), defaultdict(float), defaultdict(int)
    by_pair = defaultdict(list)
    for r in st_rows:
        by_pair[frozenset((norm(r[1]), norm(r[2])))].append(r)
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
            out[k]["rate"] = tuple(s180[x] / legs[x] if legs[x] else None for x in (a, b))
            out[k]["rn"] = (n[a], n[b])
            fmt = None
            for r in by_pair.get(frozenset((a, b)), []):
                if abs((date.fromisoformat(r[0]) - date.fromisoformat(out[k]["day"])).days) <= TWIN_DAYS:
                    hi = max(r[5] or 0, r[6] or 0)
                    if 3 <= hi <= 13 and (r[7] or (r[5] or 0) + (r[6] or 0)) >= hi:
                        fmt = int(hi)
                    break
            out[k]["first_to"] = fmt
        else:
            _, h, aw, sh, sa, gh, ga, lg = st_rows[k]
            n_legs = lg or ((gh or 0) + (ga or 0))
            if not n_legs:
                continue
            for name, c in ((norm(h), sh), (norm(aw), sa)):
                s180[name] = s180[name] * dec + c
                legs[name] = legs[name] * dec + n_legs
                n[name] += 1
    return out


# ---------------------------------------------------------------- report

def _line_of(rec) -> float | None:
    if rec["hc"]:
        return abs(float(rec["hc"]))
    m = re.search(r"(\d+(?:\.\d+)?)", rec["runner"] or "")
    return float(m.group(1)) if m else None


def _stat(bets):
    n = len(bets)
    if not n:
        return None
    wins = sum(w for *_, w in bets)
    exp = sum(1 / p for _, p, _ in bets)
    var = sum((1 / p) * (1 - 1 / p) for _, p, _ in bets)
    pnl = sum((p - 1) * (1 - COMM) if w else -1 for _, p, w in bets)
    return n, pnl / n, wins / exp, (wins - exp) / math.sqrt(var) if var else 0.0


def _show(label, bets) -> str:
    st = _stat(bets)
    if not st:
        return f"  {label:40} no bets"
    years = sorted({b[0][:4] for b in bets})
    per = " ".join(f"{y[2:]}:{_stat([b for b in bets if b[0].startswith(y)])[2]:.2f}" for y in years)
    return f"  {label:40} n{st[0]:<5} ROI {st[1]:+6.1%} A/E {st[2]:.2f} z {st[3]:+.1f} | {per}"


def report(rows) -> str:
    out = ["DARTS 180s MARKETS - Betfair last pre-play prices v our Poisson price (Statorium 180s per leg)", ""]
    n_most = sum(1 for m in rows if m["most"])
    n_tot = sum(1 for m in rows if m["total"])
    out.append(f"Betfair events with a most-180s market: {n_most} · with total-180s lines: {n_tot}")

    # plain market checks (no model)
    plain = defaultdict(list)
    for m in rows:
        for r in m["most"]:
            if not r["pre"] or r["pre"] > CAP:
                continue
            if norm(r["runner"]) in ("tie", "draw"):
                plain["most 180s: TIE"].append((m["day"], r["pre"], r["won"]))
            else:
                plain["most 180s: players"].append((m["day"], r["pre"], r["won"]))
        for r in m["total"]:
            if r["pre"] and r["pre"] <= CAP:
                side = "OVER" if "over" in (r["runner"] or "").lower() else "UNDER"
                plain[f"total 180s: every {side}"].append((m["day"], r["pre"], r["won"]))
                if 1.5 <= r["pre"] <= 3.0:
                    plain[f"total 180s: {side} main lines 1.5-3"].append((m["day"], r["pre"], r["won"]))
    out += ["", "PLAIN MARKET CHECKS (no model) - backing everything in the group at the last pre-play price"]
    for k in ("most 180s: players", "most 180s: TIE", "total 180s: every OVER", "total 180s: every UNDER",
              "total 180s: OVER main lines 1.5-3", "total 180s: UNDER main lines 1.5-3"):
        out.append(_show(k, plain.get(k, [])))

    # model
    usable = [m for m in rows if m["first_to"] and min(m["rn"]) >= RATE_MIN and None not in m["rate"]]
    out += ["", f"MODEL - events with both players' 180s rates ({RATE_MIN}+ earlier matches) and a legs format: "
                f"{len(usable)}"]
    groups = defaultdict(list)
    for m in usable:
        p0 = (1 / m["pre"][0]) / (1 / m["pre"][0] + 1 / m["pre"][1])
        q = leg_prob(p0, m["first_to"])
        legs = expected_legs(q, m["first_to"])
        la, lb = m["rate"][0] * legs, m["rate"][1] * legs
        pa, pt, pb = most(la, lb)
        for r in m["most"]:
            nr = norm(r["runner"])
            ours = pt if nr in ("tie", "draw") else pa if nr == m["p"][0] else pb if nr == m["p"][1] else None
            if ours and r["pre"] and 1.01 <= r["pre"] <= CAP:
                for edge in (1.05, 1.10, 1.20):
                    if r["pre"] * ours >= edge:
                        groups[f"most 180s  edge {edge:.2f}"].append((m["day"], r["pre"], r["won"]))
        for r in m["total"]:
            line = _line_of(r)
            if line is None or not r["pre"] or not (1.01 <= r["pre"] <= CAP):
                continue
            po = p_over(la + lb, line)
            ours = po if "over" in (r["runner"] or "").lower() else 1 - po
            side = "over" if "over" in (r["runner"] or "").lower() else "under"
            for edge in (1.05, 1.10, 1.20):
                if ours > 0 and r["pre"] * ours >= edge:
                    groups[f"total 180s edge {edge:.2f}"].append((m["day"], r["pre"], r["won"]))
                    if 1.5 <= r["pre"] <= 3.0:
                        groups[f"total 180s edge {edge:.2f} main {side}"].append((m["day"], r["pre"], r["won"]))
    for k in sorted(groups):
        out.append(_show(k, groups[k]))
    if not groups:
        out.append("  no model bets (need the side-markets download and Statorium data to overlap)")
    return "\n".join(out)


def run(db) -> str:
    from .dartself import name_map
    rows = matches_with_markets(db)
    if not rows:
        return "No 180s markets in darts.sqlite yet - run dartsbfdl --extra --alltypes first."
    st = _st(db)
    nm = name_map({p for m in rows for p in m["p"]}, {norm(x) for r in st for x in (r[1], r[2])})
    for m in rows:
        old = m["p"]
        m["p"] = [nm.get(p, p) for p in old]
        for r in m["most"]:  # runner names follow the same mapping
            nr = norm(r["runner"])
            if nr in old:
                r["runner"] = m["p"][old.index(nr)]
    return report(attach_rates(rows, st)) + "\n\n" + market_names(db)


def market_names(db) -> str:
    """Every 180s market name seen (so nothing is silently ignored)."""
    rows = db.execute("SELECT market, COUNT(*) FROM dbf WHERE market LIKE '%180%' GROUP BY 1 ORDER BY 2 DESC "
                      "LIMIT 12").fetchall()
    return "180s market names seen: " + ", ".join(f"{n} ({c})" for n, c in rows)
