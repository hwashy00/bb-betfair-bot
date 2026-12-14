"""Darts LEG MODEL -> every market. Read-only on darts.sqlite.

1. LEG MODEL. P(the player throwing first holds the leg) = logistic(w0 + w1 x average gap/5 + w2 x checkout% gap/5),
   gaps = thrower minus receiver. Ratings: each player's 3-dart average and checkout % weighted to recent matches
   (half-life HL matches) from Statorium matches on EARLIER days only. Learnt on Statorium legs before LEG_SPLIT
   (who threw first, who won each leg), checked on legs after it.
2. FORMAT SIMULATOR (dartssim): both hold chances -> exact chance of every final score for that format (legs, or
   sets of first-to-3 legs) -> fair prices for match odds, handicaps, total legs/sets and correct scores at once.
3. BACKTEST v BETFAIR, leak-free periods only: before 2026 (the leg model is learnt on 2026 legs, no overlap) and
   after LEG_SPLIT. Split by tier (floor = Players Championships, Euro Tour, TV majors) and format. Twin guard:
   a Statorium record of the same pair within TWIN_DAYS of a Betfair match never feeds that match's ratings.
4. FATIGUE (floor days): a player's previous match that day - long (deciding leg) v short - against the price."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date

from .darts180 import _show
from .dartself import name_map, norm
from .dartshco import _fit, _logit
from .dartspress import is_floor, is_sets
from .dartssim import match_dist, p_cover, p_over, p_win

HL = 40
MIN_N = 15
LEG_SPLIT = "2026-07-01"
BLEND_SPLIT = "2024-01-01"
TWIN_DAYS = 2
CAP = 15.0
_CS = re.compile(r"^(.*\S)\s+(\d+)\s*-\s*(\d+)$")
_LINE = re.compile(r"(\d+(?:\.\d+)?)")


def tier_of(league: str | None) -> str:
    lg = (league or "").lower()
    if not lg:
        return "unknown"
    if is_floor(league):
        return "floor (Players Ch.)"
    if lg.startswith("pdc") or "european championship" in lg:
        return "TV major"
    return "Euro Tour"


def fmt_group(n: int, sets: bool) -> str:
    if sets:
        return "sets"
    return "first to 4-6" if n <= 6 else "first to 7-9" if n <= 9 else "first to 10+"


# ---------------------------------------------------------------- ratings

class Ratings:
    def __init__(self):
        self.f = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0])  # avg sum, avg w, co sum, co w, n

    def get(self, p):
        a = self.f.get(p)
        if not a or a[4] < MIN_N or not a[1]:
            return None
        return {"avg": a[0] / a[1], "co": a[2] / a[3] if a[3] >= 5 else None, "n": a[4]}

    def add(self, r):
        dec = 0.5 ** (1 / HL)
        for name, avg, co in ((norm(r["home"]), r["avg_h"], r["co_h"]), (norm(r["away"]), r["avg_a"], r["co_a"])):
            a = self.f[name]
            a[4] += 1
            if avg:
                a[0] = a[0] * dec + avg
                a[1] = a[1] * dec + 1
            if co:
                a[2] = a[2] * dec + co
                a[3] = a[3] * dec + 1


def x_leg(t, r):
    """Features for 'thrower t holds against receiver r'."""
    co = (t["co"] - r["co"]) / 5 if t["co"] is not None and r["co"] is not None else 0.0
    return [1.0, (t["avg"] - r["avg"]) / 5, co]


def p_hold(w, t, r):
    z = sum(a * b for a, b in zip(w, x_leg(t, r)))
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def _st(db):
    from .dartsstat import ensure
    ensure(db)
    cols = ["match_id", "day", "league", "home", "away", "score_h", "score_a", "avg_h", "avg_a", "co_h", "co_a"]
    rows = db.execute("""SELECT match_id, day, league, home, away, score_h, score_a, avg_h, avg_a, coacc_h, coacc_a
                         FROM st_match WHERE day != '' ORDER BY day, match_id""").fetchall()
    return [dict(zip(cols, r)) for r in rows]


def _legs(db):
    out = defaultdict(list)
    for mid, s, w in db.execute("""SELECT match_id, starter, winner FROM st_leg WHERE starter IN (0, 1)
                                   AND winner IN (0, 1) ORDER BY match_id, set_no, leg_no"""):
        out[mid].append((s, w))
    return out


def leg_rows(st, legs):
    """[(day, x, hold)] for every leg of a Statorium match where both players are rated (earlier days only)."""
    rt = Ratings()
    out = []
    i = 0
    while i < len(st):
        j = i
        while j < len(st) and st[j]["day"] == st[i]["day"]:
            j += 1
        for r in st[i:j]:
            lg = legs.get(r["match_id"])
            if not lg:
                continue
            fh, fa = rt.get(norm(r["home"])), rt.get(norm(r["away"]))
            if not fh or not fa:
                continue
            for s, w in lg:
                t, rc = (fh, fa) if s == 1 else (fa, fh)
                out.append((r["day"], x_leg(t, rc), int(w == s)))
        for r in st[i:j]:
            rt.add(r)
        i = j
    return out


def fit_legs(rows):
    train = [(x, y) for d, x, y in rows if d < LEG_SPLIT]
    if len(train) < 500:
        return None, len(train)
    return _fit([x for x, _ in train], [y for _, y in train]), len(train)


def leg_report(rows, w, n_train) -> list[str]:
    out = ["1. LEG MODEL - chance the player throwing first holds",
           f"  learnt on {n_train} legs before {LEG_SPLIT}: hold = logistic({w[0]:+.3f} {w[1]:+.3f} x avg gap/5 "
           f"{w[2]:+.3f} x checkout% gap/5)   (average-player hold {1 / (1 + math.exp(-w[0])):.1%})"]
    test = [(x, y) for d, x, y in rows if d >= LEG_SPLIT]
    if not test:
        return out + ["  no legs after the split to check on yet"]
    base = sum(y for _, y in test) / len(test)
    ll_m = ll_b = 0.0
    cal = defaultdict(lambda: [0, 0.0, 0])
    for x, y in test:
        p = 1 / (1 + math.exp(-sum(a * b for a, b in zip(w, x))))
        ll_m -= math.log(p if y else 1 - p)
        ll_b -= math.log(base if y else 1 - base)
        c = cal[min(9, int(p * 10))]
        c[0] += 1
        c[1] += p
        c[2] += y
    n = len(test)
    out.append(f"  checked on {n} later legs: log loss {ll_m / n:.4f} v 'everyone holds {base:.0%}' {ll_b / n:.4f} "
               f"(lower = better)")
    out.append("  predicted -> real hold:  " + " · ".join(f"{c[1] / c[0]:.0%}->{c[2] / c[0]:.0%}"
                                                          for _, c in sorted(cal.items()) if c[0] >= 200))
    return out


# ---------------------------------------------------------------- Betfair events

def bf_events(db):
    """event_id -> {"day", "mo": {norm name: (name, pre, open, won)}, "hc": [...], "tot": [...], "cs": [...],
    "sets": bool, "n": first-to from correct score or None}."""
    evs = defaultdict(lambda: {"mo": {}, "hc": [], "tot": [], "cs": [], "sets": False, "n": None, "day": None})
    kinds = {}
    for mid, ev, day, mname, mtype in db.execute(
            """SELECT market_id, event_id, day, market, mtype FROM dbf WHERE day < '2027' AND team = 0
               AND event NOT LIKE '%- test%'"""):
        ml = (mname or "").strip().lower()
        k = ("mo" if mtype == "MATCH_ODDS" else "hc" if ml in ("handicap", "set handicap") else
             "tot" if ml in ("total legs", "total sets") else "cs" if ml == "correct score" else None)
        if "set" in ml:
            evs[ev]["sets"] = True
        evs[ev]["day"] = day
        if k:
            kinds[mid] = (ev, k, ml)
    for mid, name, hc, won, pre, opn in db.execute(
            """SELECT r.market_id, r.name, r.hc, r.won, r.pre, r.open FROM dbf_run r JOIN dbf m USING (market_id)
               WHERE r.won IN (0, 1) AND m.day < '2027' AND m.team = 0"""):
        if mid not in kinds:
            continue
        ev, k, ml = kinds[mid]
        e = evs[ev]
        if k == "mo":
            e["mo"][norm(name)] = (name, pre, opn, won)
        elif k == "hc":
            e["hc"].append({"who": norm(name), "line": float(hc or 0), "won": won, "pre": pre, "sets": "set" in ml})
        elif k == "tot":
            nm = (name or "").lower()
            side = "over" if ("over" in nm or "more" in nm) else "under" if ("under" in nm or "fewer" in nm) else None
            line = abs(float(hc)) if hc else None
            if line is None:
                mt = _LINE.search(nm)
                line = float(mt.group(1)) if mt else None
            if side and line is not None:
                e["tot"].append({"over": side == "over", "line": line, "won": won, "pre": pre, "sets": "set" in ml})
        else:
            mt = _CS.match(name or "")
            if mt:
                who, a, b = norm(mt.group(1)), int(mt.group(2)), int(mt.group(3))
                e["cs"].append({"who": who, "a": a, "b": b, "won": won, "pre": pre})
                if a > b and (e["n"] is None or a > e["n"]):
                    e["n"] = a
    return {ev: e for ev, e in evs.items() if len(e["mo"]) == 2 and e["day"]}


def attach(evs, st):
    """Ratings at each Betfair event (earlier days, twin-guarded) + format and tier from the Statorium twin."""
    names = {norm(r["home"]) for r in st} | {norm(r["away"]) for r in st}
    nm = name_map({p for e in evs.values() for p in e["mo"]}, names)
    pairs = defaultdict(list)
    for ev, e in evs.items():
        a, b = (nm.get(p, p) for p in e["mo"])
        e["p"] = (a, b)
        e["bf"] = list(e["mo"])
        pairs[frozenset((a, b))].append(e["day"])
    twin = {}
    for r in st:
        twin.setdefault(frozenset((norm(r["home"]), norm(r["away"]))), []).append(r)

    def key(r):
        days = pairs.get(frozenset((norm(r["home"]), norm(r["away"]))))
        d = r["day"]
        if days:
            d0 = date.fromisoformat(r["day"])
            later = [x for x in days if 0 <= (date.fromisoformat(x) - d0).days <= TWIN_DAYS]
            if later:
                d = max(d, max(later))
        return d

    order = sorted([(e["day"], 0, ev) for ev, e in evs.items()] + [(key(r), 1, k) for k, r in enumerate(st)],
                   key=lambda x: (x[0], x[1]))
    rt = Ratings()
    for _, kind, k in order:
        if kind == 1:
            rt.add(st[k])
            continue
        e = evs[k]
        a, b = e["p"]
        e["f"] = (rt.get(a), rt.get(b))
        d0 = date.fromisoformat(e["day"])
        tw = next((r for r in twin.get(frozenset((a, b)), [])
                   if abs((date.fromisoformat(r["day"]) - d0).days) <= TWIN_DAYS), None)
        e["tier"] = tier_of(tw["league"]) if tw else "unknown"
        if tw and is_sets(tw["league"]):
            e["sets"] = True
        if e["n"] is None and tw and tw["score_h"] is not None and tw["score_a"] is not None:
            e["n"] = max(tw["score_h"], tw["score_a"])
    return evs


def price_event(e, w):
    """Our full score distribution for the event (A = first Betfair runner), or None."""
    fa, fb = e.get("f", (None, None))
    n = e.get("n")
    if not fa or not fb or not n or n < 2 or (e["sets"] and n > 7) or (not e["sets"] and (n < 3 or n > 20)):
        return None
    return match_dist(p_hold(w, fa, fb), p_hold(w, fb, fa), n, e["sets"])


# ---------------------------------------------------------------- reports

def _period(day):
    return "test" if day < "2026-01-01" or day >= LEG_SPLIT else None


def match_report(evs, w) -> list[str]:
    rows = []
    for e in evs.values():
        if not _period(e["day"]):
            continue
        d = price_event(e, w)
        if d is None:
            continue
        (na, pa, oa, wa), (nb, pb, ob, wb) = (e["mo"][k] for k in e["bf"])
        if not pa or not pb or wa + wb != 1:
            continue
        ours = p_win(d)
        mk = (1 / pa) / (1 / pa + 1 / pb)
        mo = (1 / oa) / (1 / oa + 1 / ob) if oa and ob else None
        rows.append({"day": e["day"], "tier": e["tier"], "fmt": fmt_group(e["n"], e["sets"]), "ours": ours,
                     "mk": mk, "mo": mo, "pre": (pa, pb), "open": (oa, ob), "won": (wa, wb)})
    out = ["", "2. MATCH ODDS - leg model + simulator v Betfair (periods the leg model never saw: before 2026, and "
               f"from {LEG_SPLIT})", f"  matches priced: {len(rows)}"]
    if not rows:
        return out
    # log loss by tier / format
    def ll(rs, key):
        s = 0.0
        for r in rs:
            p = r[key]
            s -= math.log(max(1e-9, p if r["won"][0] else 1 - p))
        return s / len(rs)
    out.append(f"  {'group':24}{'n':>7}{'ours':>9}{'market':>9}   (log loss, lower = better)")
    groups = defaultdict(list)
    for r in rows:
        groups["all"].append(r)
        groups[r["tier"]].append(r)
        groups[r["fmt"]].append(r)
    for g in ("all", "floor (Players Ch.)", "Euro Tour", "TV major", "unknown", "first to 4-6", "first to 7-9",
              "first to 10+", "sets"):
        rs = groups.get(g)
        if rs and len(rs) >= 50:
            out.append(f"  {g:24}{len(rs):>7}{ll(rs, 'ours'):>9.4f}{ll(rs, 'mk'):>9.4f}")
    # blend: logistic(a logit market + b logit ours), learnt before BLEND_SPLIT
    out.append("")
    for price_key, mk_key, label in (("pre", "mk", "last pre-play"), ("open", "mo", "opening")):
        tr = [r for r in rows if r["day"] < BLEND_SPLIT and r[mk_key]]
        te = [r for r in rows if r["day"] >= BLEND_SPLIT and r[mk_key]]
        if len(tr) < 300 or not te:
            out.append(f"  blend at {label} prices: not enough data")
            continue
        wb = _fit([[_logit(r[mk_key]), _logit(r["ours"])] for r in tr], [r["won"][0] for r in tr], ridge=1.0)
        out.append(f"  BLEND at {label} prices (learnt before {BLEND_SPLIT} on {len(tr)}): "
                   f"{wb[0]:.2f} x market + {wb[1]:.2f} x ours  (ours near 0 = adds nothing)")
        g = defaultdict(list)
        for r in te:
            pb_ = 1 / (1 + math.exp(-(wb[0] * _logit(r[mk_key]) + wb[1] * _logit(r["ours"]))))
            for i, p in ((0, pb_), (1, 1 - pb_)):
                price = r[price_key][i]
                if not price or not (1.01 <= price <= CAP):
                    continue
                for edge in (1.03, 1.05, 1.10):
                    if p * price >= edge:
                        b = (r["day"], price, r["won"][i])
                        g[f"blend {label[:4]} edge {edge:.2f}"].append(b)
                        g[f"blend {label[:4]} edge {edge:.2f} {r['tier'][:5]}"].append(b)
        for k in sorted(g):
            if len(g[k]) >= 30:
                out.append(_show(k, g[k]))
    # format test: favourites by format and tier (does the market price 'better player' the same at every length?)
    out += ["", "  FORMAT TEST - back every market favourite at the last pre-play price, and how far our model's chance "
                "for him differs from the market's:"]
    g = defaultdict(list)
    diff = defaultdict(list)
    for r in rows:
        i = 0 if r["mk"] >= 0.5 else 1
        p_ours = r["ours"] if i == 0 else 1 - r["ours"]
        p_mk = r["mk"] if i == 0 else 1 - r["mk"]
        price = r["pre"][i]
        if 1.01 <= price <= CAP:
            for key in (r["fmt"], f"{r['tier']} / {r['fmt']}"):
                g[key].append((r["day"], price, r["won"][i]))
                diff[key].append(p_ours - p_mk)
    for k in sorted(g, key=lambda x: (x.count("/"), x)):
        if len(g[k]) >= 100:
            out.append(_show(f"fav {k}"[:40], g[k]) + f"  ours-market {sum(diff[k]) / len(diff[k]) * 100:+.1f}pt")
    return out


def side_report(evs, w) -> list[str]:
    g = defaultdict(list)
    n_ev = 0
    for e in evs.values():
        if not _period(e["day"]) or not (e["hc"] or e["tot"] or e["cs"]):
            continue
        d = price_event(e, w)
        if d is None:
            continue
        n_ev += 1
        a = e["bf"][0]
        unit = "sets" if e["sets"] else "legs"
        t = e["tier"][:5]
        for r in e["hc"]:
            if r["line"] % 1 == 0 or not r["pre"] or not (1.5 <= r["pre"] <= 3.0) or r["sets"] != e["sets"]:
                continue
            ours = p_cover(d, r["line"], r["who"] == a)
            for edge in (1.05, 1.10, 1.20):
                if ours > 0 and r["pre"] * ours >= edge:
                    b = (e["day"], r["pre"], r["won"])
                    g[f"HC {unit} edge {edge:.2f}"].append(b)
                    g[f"HC {unit} edge {edge:.2f} {t}"].append(b)
        for r in e["tot"]:
            if r["line"] % 1 == 0 or not r["pre"] or not (1.5 <= r["pre"] <= 3.0) or r["sets"] != e["sets"]:
                continue
            po = p_over(d, r["line"])
            ours = po if r["over"] else 1 - po
            for edge in (1.05, 1.10, 1.20):
                if ours > 0 and r["pre"] * ours >= edge:
                    b = (e["day"], r["pre"], r["won"])
                    g[f"TOTAL {unit} {'over' if r['over'] else 'under'} edge {edge:.2f}"].append(b)
        for r in e["cs"]:
            if not r["pre"] or not (1.01 <= r["pre"] <= 30) or r["a"] <= r["b"]:
                continue
            ours = d.get((r["a"], r["b"]) if r["who"] == a else (r["b"], r["a"]), 0.0)
            for edge in (1.10, 1.20, 1.30):
                if ours > 0 and r["pre"] * ours >= edge:
                    b = (e["day"], r["pre"], r["won"])
                    g[f"CS {unit} edge {edge:.2f}"].append(b)
                    g[f"CS {unit} edge {edge:.2f} {t}"].append(b)
    out = ["", f"3. SIDE MARKETS - our prices v Betfair last price (main lines 1.5-3 for handicaps/totals, correct "
               f"scores up to 30), leak-free periods. Events priced: {n_ev}"]
    for k in sorted(g):
        if len(g[k]) >= 20:
            out.append(_show(k, g[k]))
    if not g:
        out.append("  no side-market bets")
    return out


# ---------------------------------------------------------------- fatigue

def fatigue_report(db, st) -> list[str]:
    """Players Championship days: back the player whose previous match that day was SHORTER (fresher)."""
    from .dartspress import _bf, _price
    idx = _bf(db, {norm(r["home"]) for r in st} | {norm(r["away"]) for r in st})
    g = defaultdict(list)
    day_rows = defaultdict(list)
    for r in st:
        if is_floor(r["league"]):
            day_rows[r["day"]].append(r)
    for day, rs in day_rows.items():
        last = {}   # player -> (legs in his previous match today, decider?)
        count = defaultdict(int)
        for r in sorted(rs, key=lambda x: x["match_id"]):
            h, a = norm(r["home"]), norm(r["away"])
            sh, sa = r["score_h"], r["score_a"]
            pr = _price(idx, h, a, day)
            if pr and h in last and a in last:
                for me, op in ((h, a), (a, h)):
                    price, won = pr[me]
                    if not (1.01 <= price <= CAP):
                        continue
                    b = (day, price, won)
                    gap = last[op][0] - last[me][0]
                    if gap >= 3:
                        g["fresher: previous match 3+ legs shorter"].append(b)
                    if gap >= 5:
                        g["fresher: previous match 5+ legs shorter"].append(b)
                    if last[me][1] and not last[op][1]:
                        g["came through a decider, opponent didn't"].append(b)
                    g[f"his match no. {min(count[me] + 1, 5)}{'+' if count[me] >= 4 else ''} of the day"].append(b)
            if sh is not None and sa is not None:
                legs = sh + sa
                dec = abs(sh - sa) == 1
                for p in (h, a):
                    last[p] = (legs, dec)
                    count[p] += 1
    out = ["", "4. FATIGUE - Players Championship days, back the player at his last pre-play price:"]
    for k in ("fresher: previous match 3+ legs shorter", "fresher: previous match 5+ legs shorter",
              "came through a decider, opponent didn't", "his match no. 2 of the day", "his match no. 3 of the day",
              "his match no. 4 of the day", "his match no. 5+ of the day"):
        out.append(_show(k, g.get(k, [])))
    out.append("  ('his match no. N' rows back BOTH players, so about 1.00 is expected - they show the general level)")
    return out


def run(db) -> str:
    st = _st(db)
    legs = _legs(db)
    rows = leg_rows(st, legs)
    w, n_train = fit_legs(rows)
    out = ["DARTS LEG MODEL -> EVERY MARKET", ""]
    if not w:
        return "\n".join(out + [f"not enough Statorium legs to learn from ({n_train})"])
    out += leg_report(rows, w, n_train)
    evs = attach(bf_events(db), st)
    out += match_report(evs, w)
    out += side_report(evs, w)
    out += fatigue_report(db, st)
    return "\n".join(out)
