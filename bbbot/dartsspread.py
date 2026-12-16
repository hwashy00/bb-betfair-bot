"""Harry's idea: steady v boom-or-bust 180s hitters.

Some players (big names too) hit roughly the same number of 180s every match; others swing between big nights
and blanks. The market (and our own model) prices 180s off a player's AVERAGE. If a player's 180s are spread out
wider than chance, his count lands under his average more often than not -> Unders / lays on his off days.

Consistency, leak-free: before each match we know a player's 180s per leg (weighted to recent, as darts180) and how
far his EARLIER matches strayed from what that rate expected:
    spread = sum (actual - expected)^2 / sum expected      (decayed, half-life SPREAD_HL matches)
Pure chance (Poisson) gives about 1. Higher = boom or bust, lower = steady. Groups are cut at the terciles of
pre-match spreads from the PREVIOUS year, so nothing about a test year decides who is 'boom or bust'.

Pre-set hypotheses (so it's not a fishing trip):
  H0  spread is a real trait: boom-or-bust players stay wilder in their NEXT matches (Statorium only, no prices)
  H1  boom-or-bust big hitters: their own '180s or more' lines BELOW their expected count lose more than priced
      (= lay / under value on their off days)
  H2  matches with a boom-or-bust big hitter: Total 180s Unders win more than priced
  H3  the reverse - steady players: Overs on lines below their expected count win more than priced
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from . import darts180 as D
from .dartself import norm

SPREAD_HL = 40   # matches
SPREAD_MIN = 15  # earlier matches with an expected count before a player gets a spread
SPLIT = "2024-01-01"
COMM = D.COMM


def _key_fn(ms):
    pairs = defaultdict(list)
    for m in ms:
        pairs[frozenset(m["p"])].append(m["day"])

    def key(r):
        day = r[0]
        days = pairs.get(frozenset((norm(r[1]), norm(r[2]))))
        if days:
            d0 = date.fromisoformat(r[0])
            later = [d for d in days if 0 <= (date.fromisoformat(d) - d0).days <= D.TWIN_DAYS]
            if later:
                day = max(day, max(later))
        return day
    return key


def attach_spread(ms, st_rows):
    """Adds m['spread'], m['off'] (share of earlier matches at <= half expected), m['sn'] (matches behind it) for
    both players, using only earlier Statorium matches (same twin guard as darts180). Also returns the Statorium-only
    'next match' records for H0: (day, spread_before, actual, expected)."""
    dec = 0.5 ** (1 / D.RATE_HL)
    ds = 0.5 ** (1 / SPREAD_HL)
    s180, legs, n = defaultdict(float), defaultdict(float), defaultdict(int)
    num, den, off, offn, sn = (defaultdict(float) for _ in range(5))
    key = _key_fn(ms)
    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(key(r), 1, j) for j, r in enumerate(st_rows)]
    events.sort()
    out = [dict(m) for m in ms]
    nxt = []

    def spread(x):
        return num[x] / den[x] if sn[x] >= SPREAD_MIN and den[x] else None

    for _, kind, k in events:
        if kind == 0:
            a, b = out[k]["p"]
            out[k]["spread"] = (spread(a), spread(b))
            out[k]["off"] = tuple(off[x] / offn[x] if offn[x] else None for x in (a, b))
            out[k]["sn"] = (int(sn[a]), int(sn[b]))
            continue
        day, h, aw, sh, sa, gh, ga, lg = st_rows[k]
        n_legs = lg or ((gh or 0) + (ga or 0))
        if not n_legs:
            continue
        for name, c in ((norm(h), sh), (norm(aw), sa)):
            if n[name] >= D.RATE_MIN and legs[name]:
                e = s180[name] / legs[name] * n_legs
                if e > 0:
                    sp = spread(name)
                    if sp is not None:
                        nxt.append((day, sp, c, e))
                    num[name] = num[name] * ds + (c - e) ** 2
                    den[name] = den[name] * ds + e
                    off[name] = off[name] * ds + (1.0 if c <= 0.5 * e else 0.0)
                    offn[name] = offn[name] * ds + 1
                    sn[name] += 1
            s180[name] = s180[name] * dec + c
            legs[name] = legs[name] * dec + n_legs
            n[name] += 1
    return out, nxt


def cuts(nxt):
    """Tercile cut points of spread, from records before SPLIT only."""
    v = sorted(sp for d, sp, _, _ in nxt if d < SPLIT)
    if len(v) < 30:
        return None
    return v[len(v) // 3], v[2 * len(v) // 3]


def year_cuts(nxt):
    """{year: (low, high)} - each year's groups cut on the PREVIOUS year's pre-match spreads (only earlier data, and
    it follows the data getting fuller - 2026 has far more floor matches than the TV-only early years)."""
    by = defaultdict(list)
    for d, sp, _, _ in nxt:
        by[int(d[:4])].append(sp)
    out = {}
    for y in sorted(by):
        v = sorted(by.get(y - 1) or [])
        if len(v) >= 30:
            out[y] = (v[len(v) // 3], v[2 * len(v) // 3])
    return out


def group(sp, ct):
    if sp is None or ct is None:
        return None
    return "steady" if sp < ct[0] else "boom-bust" if sp >= ct[1] else "middle"


def h0_report(nxt, yc) -> list[str]:
    out = ["H0  is it a real trait? Statorium only - each player's NEXT match, grouped by his spread BEFORE it",
           "    (next-match spread: 1 = chance; off night = <= half his expected 180s)"]
    for label, rows in (("before 2024", [r for r in nxt if r[0] < SPLIT]), ("2024 on    ", [r for r in nxt if r[0] >= SPLIT])):
        acc = defaultdict(lambda: [0.0, 0.0, 0, 0, 0])  # sq, exp, offs, n, unders
        for d, sp, c, e in rows:
            g = acc[group(sp, yc.get(int(d[:4])))]
            g[0] += (c - e) ** 2
            g[1] += e
            g[2] += c <= 0.5 * e
            g[3] += 1
            g[4] += c < e
        parts = []
        for g in ("steady", "middle", "boom-bust"):
            sq, ex, offs, nn, und = acc[g]
            if nn:
                parts.append(f"{g} n{nn} spread {sq / ex:.2f} off {offs / nn:.0%} under-avg {und / nn:.0%}")
        out.append(f"  {label}: " + " · ".join(parts))
    return out


def _lay(bets):
    """Laying at the same (last traded) price: + (1-comm) when the selection loses, -(p-1) when it wins.
    ROI per £1 of backer's stake. Real lay prices are a tick or two higher - treat as a best case."""
    if not bets:
        return ""
    pnl = sum(-(p - 1) if w else (1 - COMM) for _, p, w in bets)
    return f" | lay ROI {pnl / len(bets):+.1%}"


def run(db) -> str:
    rows, st = D.prepared(db)
    if not rows:
        return "No 180s markets in darts.sqlite yet - run dartsbfdl --extra --alltypes first."
    att = D.attach_rates(rows, st)
    att, nxt = attach_spread(att, st)
    yc = year_cuts(nxt)
    out = ["DARTS 180s - STEADY v BOOM-OR-BUST hitters (Harry's idea)", ""]
    if not yc:
        return "\n".join(out + ["not enough Statorium history to set the groups"])
    out.append("groups: each year cut into thirds on the PREVIOUS year's spreads (1.00 = pure chance) - "
               + " ".join(f"{y % 100}:{a:.2f}/{b:.2f}" for y, (a, b) in sorted(yc.items()))
               + f" · next-match records: {len(nxt)}")
    out += h0_report(nxt, yc)

    rates = sorted(r for m in att for r in (m.get("rate") or ()) if r)
    big = rates[len(rates) // 2] if rates else 0.25  # 'big hitter' = above the median player-match rate
    out.append(f"big hitter = 180s per leg >= {big:.2f} (median of players in Betfair 180s events)")
    cal = D.calibrate([m for m in att if m["first_to"] and min(m["rn"]) >= D.RATE_MIN and None not in m["rate"]])
    k = cal["k"] if cal else 1.0

    bets = defaultdict(list)
    dropped = 0
    sample = []
    for m in att:
        if not m["first_to"] or None in m["rate"] or min(m["rn"]) < D.RATE_MIN:
            continue
        la, lb = D._lams(m)
        lams = (la * k, lb * k)
        gs = tuple(group(s, yc.get(int(m["day"][:4]))) for s in m["spread"])
        bigs = tuple(r >= big for r in m["rate"])
        bb_big = any(g == "boom-bust" and bg for g, bg in zip(gs, bigs))
        # H1 / H3: the player's own '[name] 180s' lines (Over only)
        by_mkt = defaultdict(list)
        for r in m["player"]:
            by_mkt[r["market_id"]].append(r)
        for rs in by_mkt.values():
            i = rs[0].get("idx")
            if i is None or gs[i] is None:
                continue
            if not D.player_market_ok(m, rs, i):
                dropped += 1
                continue
            if len(sample) < 25:
                tw = m.get("twin180")
                sample.append(f"  {m['day']} {m['names'][0][:18]} v {m['names'][1][:18]} | player {i} "
                              f"exp {lams[i]:.1f} Statorium {tw[i] if tw else '-'} first_to {m['first_to']} | "
                              + " ".join(f"[{r['runner'][:22]} hc{r['hc']} {r['pre']} won{r['won']}]" for r in rs))
            for r in rs:
                line = D._line_of(r)
                if line is None or not r["pre"] or not (1.01 <= r["pre"] <= D.CAP):
                    continue
                pos = "below" if line < lams[i] else "above"
                tag = gs[i] + (" big" if bigs[i] else "")
                bets[f"player OVER line {pos} his exp · {tag}"].append((m["day"], r["pre"], r["won"]))
                bets[f"player OVER line {pos} his exp · {gs[i]}"].append((m["day"], r["pre"], r["won"]))
        # H2: match Total 180s, main-ish lines
        for x in m["total"]:
            line = D._line_of(x)
            if line is None or not x["pre"] or not (1.5 <= x["pre"] <= 3.0) or None in gs:
                continue
            side = "OVER " if D._is_over(x["runner"]) else "UNDER"
            combo = ("both boom-bust" if gs == ("boom-bust", "boom-bust") else
                     "both steady" if gs == ("steady", "steady") else
                     "a boom-bust big hitter" if bb_big else "other")
            b = (m["day"], x["pre"], x["won"])
            bets[f"total {side} · {combo}"].append(b)
            if bb_big:
                pos = "line below ours" if line < sum(lams) else "line above ours"
                bets[f"total {side} · boom-bust big hitter · {pos}"].append(b)

    def block(title, keys):
        out.extend(["", title])
        for key in keys:
            bs = bets.get(key, [])
            out.append(D._show(key, bs) + _lay(bs))

    pk = sorted(x for x in bets if x.startswith("player"))
    block("H1 / H3  player's own 180s lines ('X.5 or more' - Over only, so off-day value = the LAY column)",
          [x for x in pk if x.endswith(("steady", "middle", "boom-bust"))] +
          [x for x in pk if x.endswith(" big")])
    out.append(f"  (player markets dropped as void / not matching Statorium's count: {dropped})")
    block("H2  match Total 180s (prices 1.5-3.0)", sorted(x for x in bets if x.startswith("total")))
    out += ["", "SAMPLE of player 180s markets used (to check how they settle):"] + sample
    out += ["", "How to read: A/E > 1 = that bet won more than its price said. Lay ROI uses the last traded price,",
            "so real lays are a bit worse. Each line splits by year - an edge should show in most years, and with",
            f"{len(bets)} lines printed, treat anything under z ±2.5 as possibly luck. Groups only ever use earlier data."]
    return "\n".join(out)
