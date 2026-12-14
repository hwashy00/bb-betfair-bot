"""Darts LEG HANDICAP and CORRECT SCORE markets backtest (Betfair historic side markets, darts.sqlite).

Everything comes from Betfair: the match odds (last pre-play, de-vigged) give the favourite's match chance, the
settled Correct Score market gives the exact score and the format (first to N legs). Sets formats are left out
(events with a set market, or first to 4 or fewer).

Prices from the match odds: leg-win chance q that matches the match odds, legs independent (alternating throw
ignored) -> chance of every score -> fair price of every handicap line / correct score.
'Learnt' version: the real spread of scores for matches at the same match price and format, from BEFORE 2024 only,
used to price 2024+ (so the test can't see its own answers). Bets: back when Betfair's last price beats ours."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from math import comb

from .darts180 import _show, leg_prob
from .dartself import norm

CAP = 15.0
SPLIT = "2024-01-01"
BAND = 0.05  # match-chance band width for the learnt score spread
MIN_LEARN = 40  # matches needed in a band to use the learnt spread
_CS = re.compile(r"^(.*\S)\s+(\d+)\s*-\s*(\d+)$")


# ---------------------------------------------------------------- maths

def score_probs(p_match: float, n: int) -> dict[int, float]:
    """Favourite's margin (positive = favourite wins by k) -> chance, first to n, independent legs."""
    q = leg_prob(p_match, n)
    out = {}
    for l in range(n):  # loser's legs
        out[n - l] = comb(n - 1 + l, l) * q ** n * (1 - q) ** l
        out[-(n - l)] = comb(n - 1 + l, l) * (1 - q) ** n * q ** l
    return out


SET_LEGS = 3  # legs to win a set (PDC sets: best of 5 legs)


def _first_to(p: float, n: int) -> float:
    return sum(comb(n - 1 + k, k) * p ** n * (1 - p) ** k for k in range(n))


def set_probs(p_match: float, n_sets: int, set_legs: int = SET_LEGS) -> dict[int, float]:
    """Favourite's SET margin -> chance, first to n_sets sets, each set first to set_legs legs, independent legs.
    The leg chance is found so the match chance equals p_match."""
    lo, hi = 0.5, 0.999
    for _ in range(60):
        mid = (lo + hi) / 2
        if _first_to(_first_to(mid, set_legs), n_sets) < p_match:
            lo = mid
        else:
            hi = mid
    s = _first_to((lo + hi) / 2, set_legs)
    out = {}
    for l in range(n_sets):
        out[n_sets - l] = comb(n_sets - 1 + l, l) * s ** n_sets * (1 - s) ** l
        out[-(n_sets - l)] = comb(n_sets - 1 + l, l) * (1 - s) ** n_sets * s ** l
    return out


def cover(dist: dict[int, float], line: float, fav_side: bool) -> float:
    """Chance that the favourite (fav_side) or the underdog covers the handicap line given to that player."""
    return sum(p for k, p in dist.items() if ((k if fav_side else -k) + line) > 0)


# ---------------------------------------------------------------- data

def events(db):
    """One dict per non-sets event with match odds, a settled correct score and a handicap or CS market."""
    mkts = defaultdict(dict)
    for mid, ev, day, mname, mtype in db.execute(
            """SELECT market_id, event_id, day, market, mtype FROM dbf WHERE day < '2027'
               AND event NOT LIKE '%- test%' AND team = 0"""):
        ml = (mname or "").strip().lower()
        kind = ("mo" if mtype == "MATCH_ODDS" else "sets" if "set" in ml else "hc" if ml == "handicap"
                else "cs" if ml == "correct score" else None)
        if kind:
            mkts[ev][kind] = mid
            mkts[ev]["day"] = day
    runs = defaultdict(list)
    wanted = {m for d in mkts.values() for k, m in d.items() if k in ("mo", "hc", "cs")}
    for mid, name, hc, won, pre in db.execute(
            """SELECT r.market_id, r.name, r.hc, r.won, r.pre FROM dbf_run r JOIN dbf m USING (market_id)
               WHERE r.won IN (0, 1) AND m.mtype IN ('MATCH_ODDS', 'HANDICAP', 'CORRECT_SCORE')"""):
        if mid in wanted:
            runs[mid].append((name, hc, won, pre))
    out, bad = [], 0
    for ev, d in mkts.items():
        if "sets" in d or "mo" not in d or "cs" not in d or not ("hc" in d or "cs" in d):
            continue
        mo = runs.get(d["mo"], [])
        if len(mo) != 2 or not mo[0][3] or not mo[1][3]:
            continue
        names = [norm(mo[0][0]), norm(mo[1][0])]
        i0, i1 = 1 / mo[0][3], 1 / mo[1][3]
        p0 = i0 / (i0 + i1)
        fav = 0 if p0 >= 0.5 else 1
        cs_rows, result = [], None
        for name, _, won, pre in runs.get(d["cs"], []):
            mt = _CS.match(name or "")
            if not mt:
                continue
            who, a, b = norm(mt.group(1)), int(mt.group(2)), int(mt.group(3))
            if who not in names or a <= b:
                continue
            margin_fav = (a - b) if names.index(who) == fav else -(a - b)
            cs_rows.append({"margin": margin_fav, "n": a, "won": won, "pre": pre})
            if won == 1:
                result = (margin_fav, a)
        if not result or sum(r["won"] for r in cs_rows) != 1:
            continue
        n = result[1]
        if n <= 4 or any(r["n"] != n for r in cs_rows):
            continue  # sets formats / mixed formats
        hc_rows = []
        for name, line, won, pre in runs.get(d.get("hc"), []):
            who = norm(name)
            if who not in names or line is None or float(line) % 1 == 0:
                continue
            side_fav = names.index(who) == fav
            truth = int(((result[0] if side_fav else -result[0]) + float(line)) > 0)
            if truth != won:
                bad += 1
                hc_rows = None
                break
            hc_rows.append({"fav": side_fav, "line": float(line), "won": won, "pre": pre})
        out.append({"event": ev, "day": d["day"], "p_fav": max(p0, 1 - p0), "n": n, "margin": result[0],
                    "hc": hc_rows or [], "cs": cs_rows})
    return out, bad


def set_events(db):
    """Sets matches: events with a SET HANDICAP market, settled set score from the correct score market."""
    mkts = defaultdict(dict)
    for mid, ev, day, mname, mtype in db.execute(
            """SELECT market_id, event_id, day, market, mtype FROM dbf WHERE day < '2027'
               AND event NOT LIKE '%- test%' AND team = 0"""):
        ml = (mname or "").strip().lower()
        kind = ("mo" if mtype == "MATCH_ODDS" else "shc" if ml == "set handicap" else
                "cs" if ml == "correct score" else None)
        if kind:
            mkts[ev][kind] = mid
            mkts[ev]["day"] = day
    mkts = {ev: d for ev, d in mkts.items() if "shc" in d and "mo" in d}
    wanted = {m for d in mkts.values() for k, m in d.items() if k in ("mo", "shc", "cs")}
    runs = defaultdict(list)
    for mid, name, hc, won, pre in db.execute(
            """SELECT r.market_id, r.name, r.hc, r.won, r.pre FROM dbf_run r JOIN dbf m USING (market_id)
               WHERE r.won IN (0, 1) AND m.mtype IN ('MATCH_ODDS', 'HANDICAP', 'CORRECT_SCORE')"""):
        if mid in wanted:
            runs[mid].append((name, hc, won, pre))
    out, stats = [], defaultdict(int)
    for ev, d in mkts.items():
        stats["with set handicap"] += 1
        mo = runs.get(d["mo"], [])
        if len(mo) != 2 or not mo[0][3] or not mo[1][3]:
            stats["no match odds price"] += 1
            continue
        names = [norm(mo[0][0]), norm(mo[1][0])]
        i0, i1 = 1 / mo[0][3], 1 / mo[1][3]
        p0 = i0 / (i0 + i1)
        fav = 0 if p0 >= 0.5 else 1
        result = None
        for name, _, won, _ in runs.get(d.get("cs"), []):
            mt = _CS.match(name or "")
            if mt and won == 1:
                who, a, b = norm(mt.group(1)), int(mt.group(2)), int(mt.group(3))
                if who in names and a > b:
                    result = ((a - b) if names.index(who) == fav else -(a - b), a)
        if not result or result[1] > 7:
            stats["no settled set score"] += 1
            continue
        hc_rows, bad = [], False
        for name, line, won, pre in runs.get(d["shc"], []):
            who = norm(name)
            if who not in names or line is None or float(line) % 1 == 0:
                continue
            side_fav = names.index(who) == fav
            if int(((result[0] if side_fav else -result[0]) + float(line)) > 0) != won:
                bad = True
                break
            hc_rows.append({"fav": side_fav, "line": float(line), "won": won, "pre": pre})
        if bad:
            stats["handicap settlement didn't match the score"] += 1
            continue
        out.append({"event": ev, "day": d["day"], "p_fav": max(p0, 1 - p0), "n": result[1], "margin": result[0],
                    "hc": hc_rows})
    return out, stats


def sets_report(rows, stats) -> str:
    out = ["", "=" * 100, f"SETS (Worlds, Grand Prix ...) - SET HANDICAP, first to 3 legs a set. 'maths' has nothing "
                          f"fitted to results, so every year is a fair test"]
    out.append("matches: " + " · ".join(f"{k} {v}" for k, v in stats.items()) + f" · used {len(rows)} · formats: " +
               ", ".join(f"first to {k} sets ({v})" for k, v in sorted(_count(rows, 'n').items())))
    out += ["SET SCORE SPREAD - model v real:",
            f"  {'favourite price':16}{'n':>6}{'fav wins':>16}{'fav by 2+':>16}{'dog by 2+':>16}{'close (by 1)':>16}"]
    cells = defaultdict(lambda: [0] + [0.0] * 8)
    for m in rows:
        d = set_probs(m["p_fav"], m["n"])
        c = cells[_band(m["p_fav"])]
        c[0] += 1
        for j, (pred, real) in enumerate((
                (sum(p for k, p in d.items() if k > 0), m["margin"] > 0),
                (sum(p for k, p in d.items() if k >= 2), m["margin"] >= 2),
                (sum(p for k, p in d.items() if k <= -2), m["margin"] <= -2),
                (d.get(1, 0) + d.get(-1, 0), abs(m["margin"]) == 1))):
            c[1 + 2 * j] += pred
            c[2 + 2 * j] += real
    for b in ("fav under 1.3", "fav 1.3-1.6", "fav 1.6-2.0"):
        c = cells.get(b)
        if c and c[0]:
            n = c[0]
            out.append(f"  {b:16}{n:>6}" + "".join(f"{c[1 + 2 * j] / n:>9.0%} v {c[2 + 2 * j] / n:<4.0%}"
                                                    for j in range(4)))
    g = defaultdict(list)
    for m in rows:
        d = set_probs(m["p_fav"], m["n"])
        for r in m["hc"]:
            if not r["pre"] or not (1.01 <= r["pre"] <= CAP):
                continue
            b = (m["day"], r["pre"], r["won"])
            who = "favourite" if r["fav"] else "underdog"
            g[f"{who} {r['line']:+.1f} sets"].append(b)
            if 1.5 <= r["pre"] <= 3.0:
                g[f"{who} {'gives' if r['line'] < 0 else 'gets'} sets, main lines 1.5-3"].append(b)
                ours = cover(d, r["line"], r["fav"])
                for edge in (1.05, 1.10, 1.20):
                    if ours > 0 and r["pre"] * ours >= edge:
                        g[f"MODEL {who[:3]} edge {edge:.2f}"].append(b)
                        g[f"MODEL all edge {edge:.2f}"].append(b)
    out += ["", "SET HANDICAP - PLAIN CHECKS:"]
    order = ["favourite gives sets, main lines 1.5-3", "underdog gets sets, main lines 1.5-3"]
    order += sorted(k for k in g if k.startswith("favourite") and "main" not in k)
    order += sorted(k for k in g if k.startswith("underdog") and "main" not in k)
    for k in order:
        out.append(_show(k, g.get(k, [])))
    out += ["", "SET HANDICAP - MODEL (maths price from the match odds v Betfair's last price, main lines 1.5-3):"]
    for k in sorted(k for k in g if k.startswith("MODEL")):
        out.append(_show(k, g[k]))
    if not any(k.startswith("MODEL") for k in g):
        out.append("  no model bets")
    return "\n".join(out)


# ---------------------------------------------------------------- learnt spread

def learn(rows, before=SPLIT):
    """(n, band) -> {margin: share} from matches before `before`."""
    cnt = defaultdict(lambda: defaultdict(int))
    for m in rows:
        if m["day"] < before:
            cnt[(m["n"], int(m["p_fav"] / BAND))][m["margin"]] += 1
    return {k: {mg: c / sum(v.values()) for mg, c in v.items()} for k, v in cnt.items()
            if sum(v.values()) >= MIN_LEARN}


def _dist(m, learnt):
    return learnt.get((m["n"], int(m["p_fav"] / BAND))) if learnt is not None else score_probs(m["p_fav"], m["n"])


# ---------------------------------------------------------------- report

def _band(p):
    return "fav under 1.3" if p > 1 / 1.3 else "fav 1.3-1.6" if p > 1 / 1.6 else "fav 1.6-2.0"


def report(rows, bad) -> str:
    out = ["DARTS LEG HANDICAP + CORRECT SCORE - Betfair last pre-play prices (legs formats only)", ""]
    out.append(f"events: {len(rows)} · with handicap lines: {sum(1 for m in rows if m['hc'])} · formats: " +
               ", ".join(f"first to {k} ({v})" for k, v in sorted(_count(rows, 'n').items())))
    if bad:
        out.append(f"  ({bad} handicap markets dropped: settlement didn't match the correct score - void/odd)")

    # 1. is the 'independent legs' model right? predicted v real score spread
    out += ["", "SCORE SPREAD - model (independent legs) v what happened, first to 6 only:",
            f"  {'favourite price':16}{'n':>6}{'fav wins':>16}{'fav by 3+':>16}{'dog by 3+':>16}{'close (by 1)':>16}"]
    cells = defaultdict(lambda: [0] + [0.0] * 8)
    for m in rows:
        if m["n"] != 6:
            continue
        d = score_probs(m["p_fav"], 6)
        c = cells[_band(m["p_fav"])]
        c[0] += 1
        for j, (pred, real) in enumerate((
                (sum(p for k, p in d.items() if k > 0), m["margin"] > 0),
                (sum(p for k, p in d.items() if k >= 3), m["margin"] >= 3),
                (sum(p for k, p in d.items() if k <= -3), m["margin"] <= -3),
                (d.get(1, 0) + d.get(-1, 0), abs(m["margin"]) == 1))):
            c[1 + 2 * j] += pred
            c[2 + 2 * j] += real
    for b in ("fav under 1.3", "fav 1.3-1.6", "fav 1.6-2.0"):
        c = cells.get(b)
        if c and c[0]:
            n = c[0]
            out.append(f"  {b:16}{n:>6}" + "".join(f"{c[1 + 2 * j] / n:>9.0%} v {c[2 + 2 * j] / n:<4.0%}"
                                                    for j in range(4)))
    out.append("  (model v real. If real 'by 3+' is lower and 'close' higher, matches are tighter than the model - "
               "darts players hold throw - so the underdog +legs is the value side)")

    # 2. plain handicap checks
    g = defaultdict(list)
    for m in rows:
        for r in m["hc"]:
            if not r["pre"] or not (1.01 <= r["pre"] <= CAP):
                continue
            b = (m["day"], r["pre"], r["won"])
            who = "favourite" if r["fav"] else "underdog"
            give = "gives" if r["line"] < 0 else "gets"
            g[f"{who} {give} legs (any line)"].append(b)
            if 1.5 <= r["pre"] <= 3.0:
                g[f"{who} {give} legs, main lines 1.5-3"].append(b)
            if r["fav"] and r["line"] < 0:
                g[f"favourite {r['line']:+.1f}" if r["line"] > -4 else "favourite -4.5 or more"].append(b)
            if not r["fav"] and r["line"] > 0:
                g[f"underdog {r['line']:+.1f}" if r["line"] < 4 else "underdog +4.5 or more"].append(b)
    out += ["", "HANDICAP - PLAIN CHECKS (back everything in the group):"]
    keys = ["favourite gives legs (any line)", "favourite gives legs, main lines 1.5-3",
            "underdog gets legs (any line)", "underdog gets legs, main lines 1.5-3",
            "favourite -0.5", "favourite -1.5", "favourite -2.5", "favourite -3.5", "favourite -4.5 or more",
            "underdog +0.5", "underdog +1.5", "underdog +2.5", "underdog +3.5", "underdog +4.5 or more"]
    for k in keys:
        out.append(_show(k, g.get(k, [])))

    # 3. correct score plain checks
    g = defaultdict(list)
    for m in rows:
        for r in m["cs"]:
            if not r["pre"] or not (1.01 <= r["pre"] <= 50):
                continue
            b = (m["day"], r["pre"], r["won"])
            k = abs(r["margin"])
            who = "favourite" if r["margin"] > 0 else "underdog"
            g[f"CS {who} wins by 1 (e.g. 6-5)" if k == 1 else f"CS {who} wins by 2-3" if k <= 3 else
              f"CS {who} wins by 4+ (incl. whitewash)"].append(b)
            g["CS every score"].append(b)
    out += ["", "CORRECT SCORE - PLAIN CHECKS (prices up to 50):"]
    for k in ("CS every score", "CS favourite wins by 1 (e.g. 6-5)", "CS favourite wins by 2-3",
              "CS favourite wins by 4+ (incl. whitewash)", "CS underdog wins by 1 (e.g. 6-5)",
              "CS underdog wins by 2-3", "CS underdog wins by 4+ (incl. whitewash)"):
        out.append(_show(k, g.get(k, [])))

    # 4. models, 2024+ only
    learnt = learn(rows)
    out += ["", f"MODELS - bets {SPLIT} onwards only. 'maths' = independent legs from the match odds; "
                f"'learnt' = real score spread at the same match price + format before {SPLIT} "
                f"({len(learnt)} price bands with {MIN_LEARN}+ matches)"]
    g = defaultdict(list)
    for m in rows:
        if m["day"] < SPLIT:
            continue
        for tag, lt in (("maths", None), ("learnt", learnt)):
            d = _dist(m, lt)
            if not d:
                continue
            for r in m["hc"]:
                if not r["pre"] or not (1.5 <= r["pre"] <= 3.0):
                    continue
                ours = cover(d, r["line"], r["fav"])
                who = "fav" if r["fav"] else "dog"
                for edge in (1.05, 1.10, 1.20):
                    if ours > 0 and r["pre"] * ours >= edge:
                        g[f"HC {tag:6} {who} edge {edge:.2f}"].append((m["day"], r["pre"], r["won"]))
            for r in m["cs"]:
                if not r["pre"] or not (1.01 <= r["pre"] <= 50):
                    continue
                ours = d.get(r["margin"], 0)
                for edge in (1.10, 1.20, 1.30):
                    if ours > 0 and r["pre"] * ours >= edge:
                        g[f"CS {tag:6} edge {edge:.2f}"].append((m["day"], r["pre"], r["won"]))
    for k in sorted(g):
        out.append(_show(k, g[k]))
    if not g:
        out.append("  no model bets")
    return "\n".join(out)


def _count(rows, key):
    c = defaultdict(int)
    for m in rows:
        c[m[key]] += 1
    return c


def run(db) -> str:
    rows, bad = events(db)
    srows, sstats = set_events(db)
    txt = report(rows, bad) if rows else "No legs handicap / correct score events in darts.sqlite."
    return txt + "\n" + sets_report(srows, sstats)
