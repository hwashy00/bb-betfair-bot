"""Darts 'outside the box' tests. Read-only on darts.sqlite.

1. COMBO MARKETS - Betfair 'Win. Most 180s & Highest Checkout' / 'Most 180s, Highest Checkout and Win Match':
   each runner = that player wins the match AND hits the most 180s AND gets the highest checkout. Those three go
   together (the better player on the night does all of them), so a price built by multiplying the three chances
   is too long for the favourite. Our fair chance: how often a player at the same match price really did all
   three, from Statorium matches on EARLIER days only (match price from Betfair, within +-BAND).
2. VENUES - do some halls run hot or cold for 180s / averages, beyond the players' own rates? Statorium venue: the
   'PC 29 Barnsley' part of a Players Championship, otherwise the event. Checked for persistence (earlier years v
   later years) and against Betfair Total 180s markets (walk-forward venue tilt -> back Overs at hot venues, Unders
   at cold ones)."""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict
from datetime import date

from .darts180 import _is_over, _line_of, _show
from .dartself import name_map, norm

BAND = 0.05
MIN_BAND = 60      # earlier matches in the price band before we trust a combo rate
RATE_HL = 20
MIN_RATE = 10
MIN_VENUE = 60     # earlier matches at a venue before its tilt counts
HOT, COLD = 1.05, 0.95
CAP = 50.0
_PC = re.compile(r"PC\s*\d+\s+(.+)$", re.I)


def venue_of(league: str, season: str) -> str:
    if "players championship" in (league or "").lower() and "final" not in (league or "").lower():
        m = _PC.search(season or "")
        return ("PC " + m.group(1).strip().title()) if m else "PC ?"
    return league or "?"


def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, league, season, home, away, score_h, score_a, legs, s180_h, s180_a, hco_h, hco_a,
                                avg_h, avg_a FROM st_match WHERE day != '' ORDER BY day""").fetchall()


def _mo(db):
    """Betfair match odds: (frozenset(names), day) -> {name: de-vigged chance}; plus event_id -> same."""
    rows = defaultdict(list)
    ev_of = {}
    for mid, ev, day, name, pre in db.execute(
            """SELECT m.market_id, m.event_id, m.day, r.name, r.pre FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%' AND r.won IN (0, 1)"""):
        rows[mid].append((day, norm(name), pre))
        ev_of[mid] = ev
    by_pair, by_ev = {}, {}
    for mid, rs in rows.items():
        if len(rs) != 2 or not rs[0][2] or not rs[1][2]:
            continue
        i0, i1 = 1 / rs[0][2], 1 / rs[1][2]
        d = {rs[0][1]: i0 / (i0 + i1), rs[1][1]: i1 / (i0 + i1)}
        by_pair[(frozenset(d), rs[0][0])] = d
        by_ev[ev_of[mid]] = (rs[0][0], d)
    return by_pair, by_ev


# ---------------------------------------------------------------- 1. combos

def _did_all(r, home: bool):
    """True / False if the home (or away) player won + most 180s + highest checkout; None if not recorded."""
    _, _, _, _, _, sh, sa, _, ch, ca, hh, ha, _, _ = r
    if None in (sh, sa, ch, ca) or (not hh and not ha) or sh == sa:
        return None
    if (not hh and (sh or 0) > 0) or (not ha and (sa or 0) > 0):
        return None  # won legs but no checkout recorded
    me = (sh, ch, hh or 0) if home else (sa, ca, ha or 0)
    op = (sa, ca, ha or 0) if home else (sh, ch, hh or 0)
    return me[0] > op[0] and me[1] > op[1] and me[2] > op[2]


def combo_history(st, by_pair):
    """Sorted list of (day, match chance, did all three, won match, most 180s, highest checkout) per player."""
    names = {norm(x) for r in st for x in (r[3], r[4])}
    nm = name_map({p for k in by_pair for p in k[0]}, names)
    idx = {}
    for (pair, day), d in by_pair.items():
        a, b = list(pair)
        a2, b2 = nm.get(a, a), nm.get(b, b)
        idx[(frozenset((a2, b2)), day)] = {a2: d[a], b2: d[b]}
    out = []
    for r in st:
        day, h, a = r[0], norm(r[3]), norm(r[4])
        d0 = date.fromisoformat(day)
        hit = None
        for off in (0, -1, 1, -2, 2):
            hit = idx.get((frozenset((h, a)), date.fromordinal(d0.toordinal() + off).isoformat()))
            if hit:
                break
        if not hit or h not in hit or a not in hit:
            continue
        for home, name in ((True, h), (False, a)):
            res = _did_all(r, home)
            if res is None:
                continue
            sh, sa, ch, ca, hh, ha = r[5], r[6], r[8], r[9], r[10] or 0, r[11] or 0
            me = (sh, ch, hh) if home else (sa, ca, ha)
            op = (sa, ca, ha) if home else (sh, ch, hh)
            out.append((day, hit[name], res, me[0] > op[0], me[1] > op[1], me[2] > op[2]))
    out.sort()
    return out


def combo_markets(db, by_ev):
    """[(day, runner chance in the match, price, won)] for every settled combo runner with a match-odds price."""
    out = []
    for mid, ev, day, mname in db.execute("""SELECT market_id, event_id, day, market FROM dbf WHERE day < '2027'
                                             AND market LIKE '%180s%' AND market LIKE '%Checkout%'
                                             AND (market LIKE '%Win%')"""):
        mo = by_ev.get(ev)
        if not mo:
            continue
        rs = db.execute("SELECT name, won, pre FROM dbf_run WHERE market_id = ? AND won IN (0, 1)", (mid,)).fetchall()
        if len(rs) != 2:
            continue
        for name, won, pre in rs:
            p = mo[1].get(norm(name))
            if p is not None and pre:
                out.append((day, p, pre, won))
    return out


def combo_report(hist, mk) -> list[str]:
    out = ["1. COMBO MARKETS - 'wins the match + most 180s + highest checkout' (one player does all three)", ""]
    # how much do the three go together? joint v product, by match price band (all history)
    cells = defaultdict(lambda: [0, 0, 0, 0, 0])
    for _, p, alls, w, m, h in hist:
        c = cells[min(9, int(p * 10))]
        c[0] += 1
        c[1] += alls
        c[2] += w
        c[3] += m
        c[4] += h
    out.append("  match chance  matches  won  most180s  hi-checkout  ALL THREE  (if unrelated: won x 180s x checkout)")
    for b in range(1, 10):
        n, a, w, m, h = cells.get(b, (0, 0, 0, 0, 0))
        if n >= 50:
            out.append(f"  {b * 10:>3}-{b * 10 + 10}%   {n:>8} {w / n:>5.0%} {m / n:>8.0%} {h / n:>11.0%} "
                       f"{a / n:>10.1%}   {w / n * m / n * h / n:>6.1%}")
    out.append("  (ALL THREE well above the multiplied figure = they go together - a price built by multiplying is "
               "too long for that player)")
    # market: plain + walk-forward fair rate (per 1% price bin: days + running counts, so lookups are quick)
    bins = defaultdict(lambda: ([], [0], [0]))
    for day, p, alls, *_ in hist:
        dl, cn, ca = bins[int(p * 100)]
        dl.append(day)
        cn.append(cn[-1] + 1)
        ca.append(ca[-1] + int(alls))

    def fair_at(day, p):
        n = a = 0
        for b in range(int((p - BAND) * 100), int((p + BAND) * 100) + 1):
            if b in bins:
                dl, cn, ca = bins[b]
                k = bisect_left(dl, day)
                n += cn[k]
                a += ca[k]
        return (a / n) if n >= MIN_BAND else None

    g = defaultdict(list)
    for day, p, price, won in mk:
        if not (1.01 <= price <= CAP):
            continue
        b = (day, price, won)
        g["every combo runner"].append(b)
        g["match favourite's combo" if p >= 0.5 else "match underdog's combo"].append(b)
        fair = fair_at(day, p)  # earlier days only
        if fair is None:
            continue
        for edge in (1.05, 1.10, 1.20):
            if fair > 0 and price * fair >= edge:
                g[f"MODEL edge {edge:.2f}"].append(b)
                g[f"MODEL edge {edge:.2f} " + ("fav" if p >= 0.5 else "dog")].append(b)
    out += ["", f"  settled combo runners with a match price: {len(mk)}"]
    for key in ("every combo runner", "match favourite's combo", "match underdog's combo"):
        out.append(_show(key, g.get(key, [])))
    for key in sorted(k for k in g if k.startswith("MODEL")):
        out.append(_show(key, g[key]))
    return out


# ---------------------------------------------------------------- 2. venues

def venue_rows(st):
    """Per Statorium match: (day, venue, actual 180s, expected 180s, avg residual sum, avg n) - players' rates from
    EARLIER days only."""
    dec = 0.5 ** (1 / RATE_HL)
    s180, legs, n, avg, avg_w = (defaultdict(float) for _ in range(5))
    out = []
    i = 0
    while i < len(st):
        j = i
        while j < len(st) and st[j][0] == st[i][0]:
            j += 1
        for r in st[i:j]:
            day, league, season, h, a, sh, sa, lg, ch, ca = r[:10]
            ah, aa = r[12], r[13]
            H, A = norm(h), norm(a)
            nl = lg or ((sh or 0) + (sa or 0))
            if not nl or ch is None or ca is None:
                continue
            if min(n[H], n[A]) < MIN_RATE or not legs[H] or not legs[A]:
                continue
            exp = (s180[H] / legs[H] + s180[A] / legs[A]) * nl
            res, rn = 0.0, 0
            for me, av in ((H, ah), (A, aa)):
                if av and avg_w[me]:
                    res += av - avg[me] / avg_w[me]
                    rn += 1
            out.append((day, venue_of(league, season), ch + ca, exp, res, rn))
        for r in st[i:j]:
            day, league, season, h, a, sh, sa, lg, ch, ca = r[:10]
            ah, aa = r[12], r[13]
            nl = lg or ((sh or 0) + (sa or 0))
            for me, c, av in ((norm(h), ch, ah), (norm(a), ca, aa)):
                if c is not None and nl:
                    s180[me] = s180[me] * dec + c
                    legs[me] = legs[me] * dec + nl
                    n[me] += 1
                if av:
                    avg[me] = avg[me] * dec + av
                    avg_w[me] = avg_w[me] * dec + 1
        i = j
    return out


def venue_report(vr, totals) -> list[str]:
    out = ["", "=" * 100, "2. VENUES - 180s v what the two players' own rates predict (players' rates from earlier days)",
           "  ratio 1.10 = 10% more 180s than expected there. 'early' = before 2023, 'late' = 2023 on. A real venue "
           "effect shows in BOTH periods."]
    cells = defaultdict(lambda: {"early": [0, 0.0, 0.0, 0.0, 0], "late": [0, 0.0, 0.0, 0.0, 0]})
    for day, v, act, exp, res, rn in vr:
        c = cells[v]["early" if day < "2023-01-01" else "late"]
        c[0] += 1
        c[1] += act
        c[2] += exp
        c[3] += res
        c[4] += rn
    out.append(f"  {'venue':32}{'early n':>8}{'180s':>7}{'avg +/-':>9}{'late n':>8}{'180s':>7}{'avg +/-':>9}")
    rows = []
    for v, d in cells.items():
        e, l_ = d["early"], d["late"]
        if e[0] + l_[0] < 150:
            continue
        rows.append((v, e, l_))
    rows.sort(key=lambda x: -(x[1][0] + x[2][0]))
    pairs = []
    for v, e, l_ in rows[:30]:
        f = lambda c: (f"{c[0]:>8}{c[1] / c[2]:>7.2f}{c[3] / c[4]:>+9.2f}" if c[0] >= 40 and c[2] and c[4]
                       else f"{c[0]:>8}{'-':>7}{'-':>9}")
        out.append(f"  {v[:32]:32}" + f(e) + f(l_))
        if e[0] >= 40 and l_[0] >= 40 and e[2] and l_[2]:
            pairs.append((e[1] / e[2], l_[1] / l_[2]))
    if len(pairs) >= 5:
        mx = sum(a for a, _ in pairs) / len(pairs)
        my = sum(b for _, b in pairs) / len(pairs)
        sxy = sum((a - mx) * (b - my) for a, b in pairs)
        sxx = sum((a - mx) ** 2 for a, _ in pairs)
        syy = sum((b - my) ** 2 for _, b in pairs)
        corr = sxy / (sxx * syy) ** 0.5 if sxx and syy else 0.0
        out.append(f"  early v late 180s ratio, {len(pairs)} venues: correlation {corr:+.2f} (near 0 = venue 'effects' "
                   f"are luck; 0.5+ = venues really differ)")
    out += totals
    return out


def venue_market(db, st, vr) -> list[str]:
    """Total 180s markets at venues that ran hot / cold on EARLIER days -> back Overs / Unders (main lines)."""
    from .darts180 import matches_with_markets
    rows = [m for m in matches_with_markets(db) if m["total"]]
    if not rows:
        return ["", "  (no Total 180s markets)"]
    names = {norm(x) for r in st for x in (r[3], r[4])}
    nm = name_map({p for m in rows for p in m["p"]}, names)
    where = {}
    for r in st:
        where.setdefault(frozenset((norm(r[3]), norm(r[4]))), []).append((r[0], venue_of(r[1], r[2])))
    per = defaultdict(lambda: ([], [0.0], [0.0], [0]))   # venue -> days, running actual, running expected, count
    for day, v, act, exp, *_ in vr:
        dl, ra, re_, rn = per[v]
        dl.append(day)
        ra.append(ra[-1] + act)
        re_.append(re_[-1] + exp)
        rn.append(rn[-1] + 1)
    g = defaultdict(list)
    for m in rows:
        pair = frozenset(nm.get(p, p) for p in m["p"])
        d0 = date.fromisoformat(m["day"])
        v = next((vn for dd, vn in where.get(pair, []) if abs((date.fromisoformat(dd) - d0).days) <= 2), None)
        if not v:
            continue
        if v not in per:
            continue
        dl, ra, re_, rn = per[v]
        k = bisect_left(dl, m["day"])  # earlier days only
        if rn[k] < MIN_VENUE or not re_[k]:
            continue
        ratio = ra[k] / re_[k]
        tag = "hot" if ratio >= HOT else "cold" if ratio <= COLD else None
        for r in m["total"]:
            if not r["pre"] or not (1.5 <= r["pre"] <= 3.0) or _line_of(r) is None:
                continue
            over = _is_over(r["runner"])
            b = (m["day"], r["pre"], r["won"])
            g[f"all venues: every {'OVER' if over else 'UNDER'}"].append(b)
            if tag:
                g[f"{tag} venue: {'OVER' if over else 'UNDER'}"].append(b)
    out = ["", f"  AGAINST THE MARKET - Betfair Total 180s main lines (1.5-3), venue tilt from earlier days "
               f"(hot = {HOT:.2f}+ x expected, cold = {COLD:.2f} or less, {MIN_VENUE}+ earlier matches there)"]
    for key in ("all venues: every OVER", "all venues: every UNDER", "hot venue: OVER", "hot venue: UNDER",
                "cold venue: OVER", "cold venue: UNDER"):
        out.append(_show(key, g.get(key, [])))
    out.append("  (the bet: hot venue OVER and cold venue UNDER beating 'all venues')")
    return out


def run(db) -> str:
    st = _st(db)
    by_pair, by_ev = _mo(db)
    out = ["DARTS - OUTSIDE THE BOX", ""]
    hist = combo_history(st, by_pair)
    out += combo_report(hist, combo_markets(db, by_ev))
    vr = venue_rows(st)
    out += venue_report(vr, venue_market(db, st, vr))
    return "\n".join(out)
