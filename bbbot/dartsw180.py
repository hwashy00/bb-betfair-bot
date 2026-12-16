"""Do we over-predict 180s at the Worlds?

Our 180s rates come mostly from floor / Euro Tour legs matches. Tonight (Humphries v Bates) we expected 10.1 180s
against a market line of 7.5. If 180s really run lower on the Worlds stage, our Worlds 180s prices are off.

For every past Worlds match with Betfair 180s markets (2019 on):
  expected legs   = the sets simulator from the match-odds price (exact legs per set from the hold chances)
  expected 180s   = each player's 180s per leg (earlier matches only, weighted to recent) x expected legs x k
                    (k = darts180's calibration, learnt on LEGS events)
  actual          = Statorium's 180s for the match (or the settled Total 180s lines)
Then: actual / expected by edition, split into 'legs wrong' v 'rate wrong' where Statorium has the leg count;
the market's main line v actual; and a Worlds scale W learnt on the 2019-2023 editions and tested on 2024 on
(Total 180s and Most 180s bets, with and without W).
"""
from __future__ import annotations

from collections import defaultdict

from . import darts180 as D
from .dartspress import is_worlds
from .dartssim import _legs, hold_for_match, sets_match

TEST_FROM = 2024  # editions from this one on are the test


def edition(day: str) -> int:
    y, mth = int(day[:4]), int(day[5:7])
    return y if mth >= 7 else y - 1  # Dec 2024 + Jan 2025 = the 2024 edition


def legs_per_set(hA: float, hB: float) -> float:
    return sum(0.5 * (a + b) * p for af in (True, False) for (a, b), p in _legs(hA, hB, 3, af).items())


def sets_legs(p0: float, n: int) -> float:
    hA, hB = hold_for_match(min(max(p0, 0.02), 0.98), n, True)
    e_sets = sum((a + b) * q for (a, b), q in sets_match(hA, hB, n).items())
    return e_sets * legs_per_set(hA, hB)


def main_line(m) -> float | None:
    by = defaultdict(dict)
    for r in m["total"]:
        ln = D._line_of(r)
        if ln is not None and r["pre"]:
            by[ln]["over" if D._is_over(r["runner"]) else "under"] = r["pre"]
    best = None
    for ln, d in by.items():
        if "over" in d and "under" in d and 1.3 <= d["over"] <= 3.5 and 1.3 <= d["under"] <= 3.5:
            gap = abs(d["over"] - d["under"])
            if best is None or gap < best[0]:
                best = (gap, ln)
    return best[1] if best else None


def worlds_events(att):
    out = []
    for m in att:
        rec = m.get("sets_rec")
        if not rec or not is_worlds(rec["league"]) or not rec["first_to"] or not 2 <= rec["first_to"] <= 7:
            continue
        if None in m["rate"] or min(m["rn"]) < D.RATE_MIN:
            continue
        p0 = (1 / m["pre"][0]) / (1 / m["pre"][0] + 1 / m["pre"][1])
        legs = sets_legs(p0, rec["first_to"])
        s = rec["s180"]
        actual = s[0] + s[1] if s[0] is not None and s[1] is not None else D.actual_total(m)
        out.append(dict(m, ed=edition(m["day"]), exp_legs=legs, actual=actual, act_legs=rec["legs"]))
    return out


def run(db) -> str:
    rows, st = D.prepared(db)
    if not rows:
        return "No 180s markets in darts.sqlite yet - run dartsbfdl --extra --alltypes first."
    att = D.attach_rates(rows, st)
    cal = D.calibrate([m for m in att if m["first_to"] and min(m["rn"]) >= D.RATE_MIN and None not in m["rate"]])
    k = cal["k"] if cal else 1.0
    ws = worlds_events(att)
    out = ["DARTS 180s AT THE WORLDS - do we over-predict?", "",
           f"Worlds matches with Betfair 180s markets and both players rated: {len(ws)} · legs-event calibration "
           f"k = {k:.3f}"]
    if not ws:
        return "\n".join(out + ["none found"])

    out += ["", "BY EDITION  (expected = rates x expected legs x k)",
            "  edition  n    exp legs  act legs | exp 180s  actual  act/exp | per-leg act/exp | mkt line  act/line"]
    tot = defaultdict(lambda: defaultdict(float))
    for m in ws:
        e = tot[m["ed"]]
        e["n"] += 1
        if m["actual"] is not None:
            e["n_a"] += 1
            e["exp"] += k * (m["rate"][0] + m["rate"][1]) * m["exp_legs"]
            e["act"] += m["actual"]
            if m["act_legs"]:
                e["n_l"] += 1
                e["el"] += m["exp_legs"]
                e["al"] += m["act_legs"]
                e["leg_exp"] += k * (m["rate"][0] + m["rate"][1]) * m["act_legs"]
                e["leg_act"] += m["actual"]
            ml = main_line(m)
            if ml:
                e["n_m"] += 1
                e["line"] += ml
                e["line_act"] += m["actual"]
    for ed in sorted(tot):
        e = tot[ed]
        legs = f"{e['el'] / e['n_l']:8.1f}  {e['al'] / e['n_l']:8.1f}" if e["n_l"] else "       -         -"
        ratio = f"{e['act'] / e['exp']:.2f}" if e["exp"] else "-"
        per = f"{e['leg_act'] / e['leg_exp']:.2f} (n{int(e['n_l'])})" if e["leg_exp"] else "-"
        mk = (f"{e['line'] / e['n_m']:8.1f}  {e['line_act'] / e['line']:.2f} (n{int(e['n_m'])})"
              if e["n_m"] else "-")
        out.append(f"  {ed}   n{int(e['n']):<4} {legs} | {e['exp'] / max(e['n_a'], 1):8.1f}  "
                   f"{e['act'] / max(e['n_a'], 1):6.1f}  {ratio:>6} | {per:>15} | {mk}")
    learn = [m for m in ws if m["ed"] < TEST_FROM and m["actual"] is not None]
    if len(learn) < 30:
        return "\n".join(out + ["", f"only {len(learn)} learn-edition matches with a known total - too few to set W"])
    W = sum(m["actual"] for m in learn) / sum(k * (m["rate"][0] + m["rate"][1]) * m["exp_legs"] for m in learn)
    out += ["", "  act/exp under 1 = we expect too many 180s at the Worlds. 'per-leg' uses the REAL leg count, so it",
            "  isolates the 180s rate; if exp legs > act legs too, part of the gap is the legs.",
            "", f"WORLDS SCALE learnt on {TEST_FROM - 5}-{TEST_FROM - 1} editions: W = {W:.3f} "
                f"(n{len(learn)}) - tested on {TEST_FROM} on, never fitted there"]

    raw, calb, wsc = defaultdict(list), defaultdict(list), defaultdict(list)
    for m in ws:
        if m["ed"] < TEST_FROM:
            continue
        la, lb = m["rate"][0] * m["exp_legs"], m["rate"][1] * m["exp_legs"]
        for store, f, rm, rt in ((raw, 1.0, None, None),
                                 (calb, k, cal and cal["r_most"], cal and cal["r_tot"]),
                                 (wsc, k * W, cal and cal["r_most"], cal and cal["r_tot"])):
            for g, d, p, w in D._bets(m, la * f, lb * f, rm, rt):
                store[g].append((d, p, w))
    out.append(f"test-edition matches: {sum(1 for m in ws if m['ed'] >= TEST_FROM)} · RAW = no scaling (as the live "
               "Most 180s) · CAL = legs calibration · WORLDS = CAL x W")
    for g in sorted(set(raw) | set(calb) | set(wsc)):
        for tag, store in (("RAW", raw), ("CAL", calb), ("WORLDS", wsc)):
            out.append(D._show(f"{tag:6} {g}", store.get(g, [])))
    out += ["", "Small samples: a Worlds edition has ~100 matches and only some have 180s markets. Judge W by the",
            "edition table first (is act/exp below 1 most years?), the bets second."]
    return "\n".join(out)
