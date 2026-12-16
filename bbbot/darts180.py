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
    # a sets match (Worlds, World Grand Prix, World Masters) with no leg count: its score is in SETS, so it can't
    # give 180s per leg - left out (it used to count sets as legs and blow players' rates up)
    return db.execute("""SELECT day, home, away, s180_h, s180_a, score_h, score_a, legs FROM st_match
                         WHERE day != '' AND s180_h IS NOT NULL AND s180_a IS NOT NULL
                         AND NOT (legs IS NULL AND (lower(league) LIKE '%world darts championship%'
                                  OR lower(league) LIKE '%world grand prix%' OR lower(league) LIKE '%world masters%'))
                         ORDER BY day""").fetchall()


def matches_with_markets(db):
    """One dict per Betfair darts event that has a 180s market: players, day, match-odds prices, 180s runners."""
    mo = {}
    for mid, ev, day, name, sel, pre, won in db.execute(
            """SELECT m.market_id, m.event_id, m.day, r.name, r.sel, r.pre, r.won FROM dbf m JOIN dbf_run r USING
               (market_id) WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'"""):
        mo.setdefault(ev, {"day": day, "runners": []})["runners"].append((name, pre, won))
    out = defaultdict(lambda: {"most": [], "total": [], "player": []})
    # settlement check per market: most 180s = exactly one winner; total 180s = exactly one winner per line
    # (voided / abandoned markets come through with every runner lost, or every runner won)
    ok, ok_total_only = set(), set()
    player_raw = defaultdict(list)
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
        if ev not in mo or "highest checkout" in ml or "win match" in ml:
            continue
        if mid not in ok and not (ml.endswith(" 180s") and not ml.startswith(("total", "most"))):
            continue
        rec = {"market_id": mid, "runner": rname, "hc": hc, "won": won, "open": opn, "pre": pre}
        if ml.startswith("most 180") or ml == "most 180s":
            if mid in ok_total_only:
                continue
            out[ev]["most"].append(rec)
        elif ml.startswith("total 180") or ml.startswith("match total 180"):  # not per-player totals
            out[ev]["total"].append(rec)
        elif ml.endswith(" 180s") and not ml.startswith("test"):
            rec["who"] = norm(mname[:-5])  # "Michael Van Gerwen 180s" -> that player's own count
            player_raw[mid].append((ev, rec))
    # player '[name] 180s' markets: 'X.5 180s or more' lines - valid if the won lines are exactly the ones below
    # the real count. All lines lost = 0 180s OR void: flagged, decided later from Statorium's count.
    for mid, items in player_raw.items():
        lines = sorted(((_line_of(r), r["won"]) for _, r in items if _is_over(r["runner"])), key=lambda x: x[0] or 0)
        if not lines or any(x is None for x, _ in lines):
            continue
        ws = [w for _, w in lines]
        if ws != sorted(ws, reverse=True):
            continue  # not a clean 1..1 0..0 pattern
        allzero, allwon = not any(ws), all(ws)
        for ev, r in items:
            if _is_over(r["runner"]):
                r["allzero"], r["allwon"] = allzero, allwon
                out[ev]["player"].append(r)
    res = []
    for ev, mk in out.items():
        rs = mo[ev]["runners"]
        if len(rs) != 2 or not rs[0][1] or not rs[1][1]:
            continue
        if not mk["most"] and not mk["total"] and not mk["player"]:
            continue
        res.append({"event": ev, "day": mo[ev]["day"], "p": [norm(rs[0][0]), norm(rs[1][0])],
                    "names": [rs[0][0], rs[1][0]], "pre": [rs[0][1], rs[1][1]], **mk})
    return res


def attach_rates(ms, st_rows):
    """m['rate'] = 180s per leg for both players (earlier days, twin-guarded), m['rn'] = matches used,
    m['first_to'] = format of this match from its Statorium record (None if not found / sets)."""
    dec = 0.5 ** (1 / RATE_HL)
    s180, legs, n = defaultdict(float), defaultdict(float), defaultdict(int)
    # cold/hot: recent (half-life COLD_SHORT matches) v normal level (half-life COLD_LONG)
    ds, dl = 0.5 ** (1 / COLD_SHORT), 0.5 ** (1 / COLD_LONG)
    ss, ls, sl, ll = (defaultdict(float) for _ in range(4))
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
            out[k]["form"] = tuple((ss[x] / ls[x]) / (sl[x] / ll[x]) if ls[x] and sl[x] and ll[x] else None
                                   for x in (a, b))  # recent 180s rate / normal rate (0.7 = 30% down)
            fmt = None
            for r in by_pair.get(frozenset((a, b)), []):
                if abs((date.fromisoformat(r[0]) - date.fromisoformat(out[k]["day"])).days) <= TWIN_DAYS:
                    hi = max(r[5] or 0, r[6] or 0)
                    if 3 <= hi <= 13 and (r[7] or (r[5] or 0) + (r[6] or 0)) >= hi:
                        fmt = int(hi)
                    out[k]["twin180"] = (r[3], r[4]) if norm(r[1]) == a else (r[4], r[3])
                    break
            out[k]["first_to"] = None if out[k].get("sets") else fmt
        else:
            _, h, aw, sh, sa, gh, ga, lg = st_rows[k]
            n_legs = lg or ((gh or 0) + (ga or 0))
            if not n_legs:
                continue
            for name, c in ((norm(h), sh), (norm(aw), sa)):
                s180[name] = s180[name] * dec + c
                legs[name] = legs[name] * dec + n_legs
                n[name] += 1
                ss[name] = ss[name] * ds + c
                ls[name] = ls[name] * ds + n_legs
                sl[name] = sl[name] * dl + c
                ll[name] = ll[name] * dl + n_legs
    return out


COLD_SHORT = 3   # 'recent' = last few matches
COLD_LONG = 40   # 'normal level'
COLD_MIN = 15    # matches on record before a player counts


def persistence(st_rows) -> list[str]:
    """Statorium only: do cold/hot 180s spells carry on into the next match? actual / normal rate by recent form."""
    ds, dl = 0.5 ** (1 / COLD_SHORT), 0.5 ** (1 / COLD_LONG)
    ss, ls, sl, ll, n = (defaultdict(float) for _ in range(5))
    cells = defaultdict(lambda: [0, 0.0, 0.0])  # n, sum actual 180s, sum expected at normal rate
    i = 0
    while i < len(st_rows):
        day = st_rows[i][0]
        j = i
        while j < len(st_rows) and st_rows[j][0] == day:
            j += 1
        todo = []
        for r in st_rows[i:j]:
            _, h, aw, sh, sa, gh, ga, lg = r
            legs = lg or ((gh or 0) + (ga or 0))
            if not legs:
                continue
            for name, c in ((norm(h), sh), (norm(aw), sa)):
                if n[name] >= COLD_MIN and sl[name] and ll[name] and ls[name] and sl[name] / ll[name] > 0.05:
                    normal = sl[name] / ll[name]
                    ratio = (ss[name] / ls[name]) / normal
                    b = ("very cold (under 0.7)" if ratio < 0.7 else "cold 0.7-0.85" if ratio < 0.85 else
                         "normal 0.85-1.15" if ratio <= 1.15 else "hot 1.15-1.3" if ratio <= 1.3 else
                         "very hot (over 1.3)")
                    cl = cells[b]
                    cl[0] += 1
                    cl[1] += c
                    cl[2] += normal * legs
                todo.append((name, c, legs))
        for name, c, legs in todo:
            ss[name] = ss[name] * ds + c
            ls[name] = ls[name] * ds + legs
            sl[name] = sl[name] * dl + c
            ll[name] = ll[name] * dl + legs
            n[name] += 1
        i = j
    out = ["DO COLD / HOT 180s SPELLS LAST? (Statorium, every match, players with 15+ matches on record)",
           f"  recent = last ~{COLD_SHORT} matches v normal = last ~{COLD_LONG}. 'next match' = 180s actually hit "
           f"next time as a share of his normal rate (1.00 = straight back to normal, same as recent = it lasts)"]
    for b in ("very cold (under 0.7)", "cold 0.7-0.85", "normal 0.85-1.15", "hot 1.15-1.3", "very hot (over 1.3)"):
        c = cells.get(b)
        if c and c[2]:
            out.append(f"  {b:24} n{c[0]:<7} next match {c[1] / c[2]:.2f} x normal")
    return out


# ---------------------------------------------------------------- report

def _is_over(name) -> bool:
    n = (name or "").lower()
    return "over" in n or "or more" in n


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
    out += cold_report(rows)
    return "\n".join(out)


def cold_report(rows) -> list[str]:
    """Most 180s: back the underdog when the favourite (shorter most-180s price) has gone cold, and checks."""
    g = defaultdict(list)
    for m in rows:
        f = m.get("form")
        if not f or None in f or min(m.get("rn") or (0, 0)) < COLD_MIN:
            continue
        pr = {}
        for r in m["most"]:
            nr = norm(r["runner"])
            if nr in m["p"] and r["pre"]:
                pr[m["p"].index(nr)] = r
        if len(pr) != 2 or pr[0]["pre"] == pr[1]["pre"]:
            continue
        fav = 0 if pr[0]["pre"] < pr[1]["pre"] else 1
        dog = 1 - fav
        bf = (m["day"], pr[fav]["pre"], pr[fav]["won"])
        bd = (m["day"], pr[dog]["pre"], pr[dog]["won"])
        if not (1.01 <= pr[dog]["pre"] <= CAP):
            continue
        g["all: back underdog"].append(bd)
        g["all: back favourite"].append(bf)
        if f[fav] < 0.85:
            g["fav cold (<0.85): back underdog"].append(bd)
            g["fav cold (<0.85): back favourite"].append(bf)
        if f[fav] < 0.7:
            g["fav very cold (<0.7): back underdog"].append(bd)
            g["fav very cold (<0.7): back favourite"].append(bf)
        if f[dog] > 1.15:
            g["dog hot (>1.15): back underdog"].append(bd)
        if f[fav] < 0.85 and f[dog] > 1.0:
            g["fav cold + dog above normal: underdog"].append(bd)
        if f[fav] > 1.15:
            g["fav hot (>1.15): back underdog"].append(bd)
        if f[dog] < 0.85:
            g["dog cold (<0.85): back underdog"].append(bd)
    out = ["", "MOST 180s - COLD FAVOURITES (favourite = shorter most-180s price; recent 180s rate v his normal; "
               f"both players {COLD_MIN}+ matches)"]
    for k in ("all: back underdog", "all: back favourite", "fav cold (<0.85): back underdog",
              "fav cold (<0.85): back favourite", "fav very cold (<0.7): back underdog",
              "fav very cold (<0.7): back favourite", "fav cold + dog above normal: underdog",
              "dog hot (>1.15): back underdog", "fav hot (>1.15): back underdog", "dog cold (<0.85): back underdog"):
        out.append(_show(k, g.get(k, [])))
    return out


# ---------------------------------------------------------------- calibration (train before SPLIT, test after)

SPLIT = "2024-01-01"
R_GRID = (1.5, 2, 3, 4, 6, 8, 12, 20, 40, None)  # negative-binomial size; None = Poisson


def _nb(mu: float, r, cap: int = 60):
    if r is None:
        return _pmf(mu, cap)
    mu = max(mu, 1e-9)
    lp, lq = math.log(r / (r + mu)), math.log(mu / (r + mu))
    return [math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1) + r * lp + k * lq) for k in range(cap)]


def most_d(la: float, lb: float, r) -> tuple[float, float, float]:
    a, b = _nb(la, r), _nb(lb, r)
    tie = sum(x * y for x, y in zip(a, b))
    more_a, run_b = 0.0, 0.0
    for i in range(len(a)):
        more_a += a[i] * run_b
        run_b += b[i]
    return more_a, tie, max(0.0, 1 - more_a - tie)


def p_over_d(lam: float, line: float, r) -> float:
    return 1 - sum(_nb(lam, r)[:int(math.floor(line)) + 1])


def actual_total(m) -> int | None:
    """Real total 180s from the settled Over lines (Over x.5 won <=> total > x.5). None if it can't be pinned."""
    lines, won = set(), set()
    for r in m["total"]:
        if not _is_over(r["runner"]):
            continue
        ln = _line_of(r)
        if ln is None:
            continue
        lines.add(ln)
        if r["won"] == 1:
            won.add(ln)
    if not lines:
        return None
    if not won:
        return 0 if min(lines) == 0.5 else None
    top = max(won)
    if top >= max(lines) or (top + 1) not in lines:
        return None
    return int(top + 0.5)


def _lams(m):
    p0 = (1 / m["pre"][0]) / (1 / m["pre"][0] + 1 / m["pre"][1])
    legs = expected_legs(leg_prob(p0, m["first_to"]), m["first_to"])
    return m["rate"][0] * legs, m["rate"][1] * legs


def _most_ll(train, k, r) -> float:
    ll = 0.0
    for m, la, lb in train:
        pa, pt, pb = most_d(la * k, lb * k, r)
        for x in m["most"]:
            if x["won"] != 1:
                continue
            nr = norm(x["runner"])
            p = pt if nr in ("tie", "draw") else pa if nr == m["p"][0] else pb if nr == m["p"][1] else None
            if p is not None:
                ll += math.log(max(p, 1e-9))
    return ll


def calibrate(usable):
    """k = actual / predicted total 180s on training events; r_tot, r_most = best dispersion by likelihood."""
    train = [(m, *_lams(m)) for m in usable if m["day"] < SPLIT]
    tot = [(t, la + lb) for m, la, lb in train if (t := actual_total(m)) is not None]
    if len(tot) < 50:
        return None
    k = sum(t for t, _ in tot) / sum(mu for _, mu in tot)
    def ll_tot(r):
        return sum(math.log(max(_nb(mu * k, r)[min(t, 59)], 1e-12)) for t, mu in tot)
    r_tot = max(R_GRID, key=ll_tot)
    most_train = [x for x in train if x[0]["most"]]
    r_most = max(R_GRID, key=lambda r: _most_ll(most_train, k, r)) if len(most_train) >= 50 else None
    return {"k": k, "r_tot": r_tot, "r_most": r_most, "n_tot": len(tot), "n_most": len(most_train)}


def _bets(m, la, lb, r_most, r_tot):
    """[(group, day, price, won)] for one event at the given lambdas / dispersions."""
    out = []
    pa, pt, pb = most_d(la, lb, r_most)
    for x in m["most"]:
        nr = norm(x["runner"])
        ours = pt if nr in ("tie", "draw") else pa if nr == m["p"][0] else pb if nr == m["p"][1] else None
        if ours and x["pre"] and 1.01 <= x["pre"] <= CAP:
            tag = "tie" if nr in ("tie", "draw") else "player"
            for edge in (1.05, 1.10, 1.20):
                if x["pre"] * ours >= edge:
                    out.append((f"most 180s {tag:6} edge {edge:.2f}", m["day"], x["pre"], x["won"]))
    for x in m["total"]:
        line = _line_of(x)
        if line is None or not x["pre"] or not (1.5 <= x["pre"] <= 3.0):
            continue
        po = p_over_d(la + lb, line, r_tot)
        side = "over" if "over" in (x["runner"] or "").lower() else "under"
        ours = po if side == "over" else 1 - po
        for edge in (1.05, 1.10, 1.20):
            if ours > 0 and x["pre"] * ours >= edge:
                out.append((f"total main {side:5} edge {edge:.2f}", m["day"], x["pre"], x["won"]))
    return out


def calib_report(usable) -> str:
    out = ["", "=" * 100, f"CALIBRATED MODEL - correction learnt on events before {SPLIT}, bets shown {SPLIT} onwards only"]
    # how far off is the raw model? predicted v actual total by year
    by_year = defaultdict(lambda: [0, 0.0, 0])
    for m in usable:
        t = actual_total(m)
        if t is None:
            continue
        la, lb = _lams(m)
        y = by_year[m["day"][:4]]
        y[0] += t
        y[1] += la + lb
        y[2] += 1
    out.append("raw model expected total 180s v actual (events with a pinned total):")
    out.append("  " + " ".join(f"{y[2:]}: {v[1] / v[2]:.1f} v {v[0] / v[2]:.1f} (n{v[2]})" for y, v in sorted(by_year.items())))
    cal = calibrate(usable)
    if not cal:
        return "\n".join(out + ["  not enough training events with a pinned total (need 50)"])
    rs = lambda r: "Poisson" if r is None else f"{r:g}"
    out.append(f"learnt: scale k = {cal['k']:.3f} (x expected 180s) · total dispersion {rs(cal['r_tot'])} · "
               f"most-180s dispersion {rs(cal['r_most'])} · from {cal['n_tot']} totals / {cal['n_most']} most-180s "
               f"training events (lower dispersion number = 180s swing more)")
    raw, fix = defaultdict(list), defaultdict(list)
    test = [m for m in usable if m["day"] >= SPLIT]
    for m in test:
        la, lb = _lams(m)
        for g, d, p, w in _bets(m, la, lb, None, None):
            raw[g].append((d, p, w))
        for g, d, p, w in _bets(m, la * cal["k"], lb * cal["k"], cal["r_most"], cal["r_tot"]):
            fix[g].append((d, p, w))
    out.append(f"test events: {len(test)} · RAW = old model, FIX = calibrated, same matches and prices")
    for g in sorted(set(raw) | set(fix)):
        out.append(_show(f"RAW {g}", raw.get(g, [])))
        out.append(_show(f"FIX {g}", fix.get(g, [])))
    return "\n".join(out)


def prepared(db):
    """(Betfair 180s events with names mapped to Statorium + player-market idx, Statorium rows) - or (None, None)."""
    from .dartself import name_map
    rows = matches_with_markets(db)
    if not rows:
        return None, None
    st = _st(db)
    nm = name_map({p for m in rows for p in m["p"]}, {norm(x) for r in st for x in (r[1], r[2])})
    for m in rows:
        old = m["p"]
        m["p"] = [nm.get(p, p) for p in old]
        for r in m["most"]:  # runner names follow the same mapping
            nr = norm(r["runner"])
            if nr in old:
                r["runner"] = m["p"][old.index(nr)]
        for r in m["player"]:  # which of the two players the market is about
            w = r["who"]
            r["idx"] = (old.index(w) if w in old else m["p"].index(nm[w]) if nm.get(w) in m["p"] else
                        next((i for i, x in enumerate(old) if x.split()[-1:] == w.split()[-1:]), None))
    mark_sets(db, rows)
    return rows, st


def mark_sets(db, rows) -> None:
    """m['sets'] = True when the Statorium record of this match is a sets format (Worlds, World Grand Prix, World
    Masters). Their score is in SETS, so 'first to 3' would be read as legs (5 legs expected instead of ~15-20) -
    attach_rates gives them no format, so every model test leaves them out."""
    from .dartspress import is_sets
    sets = defaultdict(list)
    for day, h, a, lg, sh, sa, gh, ga, legs in db.execute(
            "SELECT day, home, away, league, s180_h, s180_a, score_h, score_a, legs FROM st_match WHERE day != ''"):
        if is_sets(lg):
            sets[frozenset((norm(h), norm(a)))].append((day, norm(h), lg, sh, sa, gh, ga, legs))
    for m in rows:
        d0 = date.fromisoformat(m["day"])
        rec = next((r for r in sets.get(frozenset(m["p"]), [])
                    if abs((date.fromisoformat(r[0]) - d0).days) <= TWIN_DAYS), None)
        m["sets"] = rec is not None
        if rec:
            day, home, lg, sh, sa, gh, ga, legs = rec
            flip = home != m["p"][0]
            m["sets_rec"] = {"league": lg, "first_to": max(gh or 0, ga or 0) or None, "legs": legs,
                             "s180": (sa, sh) if flip else (sh, sa)}


def run(db) -> str:
    rows, st = prepared(db)
    if not rows:
        return "No 180s markets in darts.sqlite yet - run dartsbfdl --extra --alltypes first."
    att = attach_rates(rows, st)
    persist = "\n".join([""] + persistence(st))
    usable = [m for m in att if m["first_to"] and min(m["rn"]) >= RATE_MIN and None not in m["rate"]]
    return (report(att) + "\n" + persist + "\n" + calib_report(usable) + "\n" + player_report(att) + "\n\n"
            + market_names(db))


def player_report(att) -> str:
    """Single-player 180s over/under lines ('Michael Van Gerwen 180s')."""
    out = ["", "=" * 100, "PLAYER 180s markets (one player's own 180s, over/under lines)"]
    evs = [m for m in att if m["player"]]
    out.append(f"events with a clean player-180s market: {len(evs)} · markets: "
               f"{len({r['market_id'] for m in evs for r in m['player']})}")
    plain, model, actual = defaultdict(list), defaultdict(list), [0, 0.0, 0]
    stat = defaultdict(int)
    for m in evs:
        ok = m["first_to"] and None not in m["rate"] and min(m["rn"]) >= RATE_MIN
        lam = None
        if ok:
            la, lb = _lams(m)
        by_mkt = defaultdict(list)
        for r in m["player"]:
            by_mkt[r["market_id"]].append(r)
        for mid, rs in by_mkt.items():
            i = rs[0].get("idx")
            if i is None:
                continue  # team (World Cup) or unmatched name
            if not player_market_ok(m, rs, i):
                stat["dropped (void / disagrees with Statorium)"] += 1
                continue  # e.g. all lines won or lost with no Statorium count to back it -> likely void
            if rs[0].get("allzero"):
                stat["zero kept"] += 1
            stat["markets"] += 1
            lam = (la, lb)[i] if ok and i is not None else None
            if lam is not None:
                t = actual_total({"total": rs})
                if t is not None:
                    actual[0] += t
                    actual[1] += lam
                    actual[2] += 1
            for r in rs:
                if not r["pre"] or not (1.01 <= r["pre"] <= CAP):
                    continue
                side = "OVER" if _is_over(r["runner"]) else "UNDER"
                b = (m["day"], r["pre"], r["won"])
                plain[f"every {side}"].append(b)
                if 1.5 <= r["pre"] <= 3.0:
                    plain[f"{side} main lines 1.5-3"].append(b)
                line = _line_of(r)
                if lam is None or line is None:
                    continue
                for tag, rr in (("Poisson", None), ("streaky", 3)):
                    po = p_over_d(lam, line, rr)
                    ours = po if side == "OVER" else 1 - po
                    for edge in (1.10, 1.20):
                        if ours > 0 and r["pre"] * ours >= edge:
                            model[f"model {tag:7} {side:5} edge {edge:.2f}"].append(b)
    out.append(f"single-player markets used: {stat['markets']} (of which 0-180s results confirmed by Statorium: "
               f"{stat['zero kept']}, dropped as void / disagreeing with Statorium: "
               f"{stat['dropped (void / disagrees with Statorium)']}) · 'X.5 180s or more' lines = OVER; there is no Under side to back")
    out.append("PLAIN CHECKS (no model):")
    for k in ("every OVER", "every UNDER", "OVER main lines 1.5-3", "UNDER main lines 1.5-3"):
        out.append(_show(k, plain.get(k, [])))
    if actual[2]:
        out.append(f"model expected v actual 180s per player-market: {actual[1] / actual[2]:.2f} v "
                   f"{actual[0] / actual[2]:.2f} (n{actual[2]})")
    out.append("MODEL (player's 180s per leg x expected legs; 'streaky' = 180s allowed to swing more):")
    for k in sorted(model):
        out.append(_show(k, model[k]))
    if not model:
        out.append("  no model bets (players need 10+ earlier Statorium matches and a known format)")
    return "\n".join(out)


def player_market_ok(m, rs, i) -> bool:
    """A '[name] 180s' market is only trusted if its settled lines agree with Statorium's count for that player
    (when we have the record). Every line lost (0 180s?) or every line WON (a void can settle that way too) needs
    Statorium to confirm it - without that, they're dropped."""
    tw = m.get("twin180")
    real = tw[i] if tw and i is not None else None
    lines = [_line_of(r) for r in rs if _is_over(r["runner"])]
    if rs[0].get("allzero"):
        return real == 0
    if rs[0].get("allwon"):
        return real is not None and lines and real > max(lines)
    if real is None:
        return True
    return actual_total({"total": rs}) in (None, real) and all((real > ln) == bool(r["won"])
                                                               for r, ln in zip([r for r in rs if _is_over(r["runner"])], lines))


def market_names(db) -> str:
    """Every 180s market name seen (so nothing is silently ignored)."""
    rows = db.execute("SELECT market, COUNT(*) FROM dbf WHERE market LIKE '%180%' GROUP BY 1 ORDER BY 2 DESC "
                      "LIMIT 12").fetchall()
    return "180s market names seen: " + ", ".join(f"{n} ({c})" for n, c in rows)
