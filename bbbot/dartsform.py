"""Darts: two market checks on data we already have (Betfair prices + Mastercaller results/averages).

4) MATCH LENGTH - short matches are more random than long ones. Is the market pricing that right? Format comes from
   the Mastercaller score of the same match (6-3 = first to 6 = best of 11). Only Betfair matches found on
   Mastercaller can be used. Sets events (World Championship, World Grand Prix) are kept apart.
5) FORM TREND - a player's recent 3-dart average (half-life SHORT_HL matches) against his long-run one (LONG_HL),
   from Mastercaller matches on EARLIER days only. Hot = recent well above long-run. Does the market catch up?

Back every runner in a group at the opening / last pre-play price; 2% commission; A/E > 1 = wins more than the
price says. Split by year so an effect has to hold in every era."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from .dartself import name_map, norm
from .dartsmkt import stats

SHORT_HL = 3
LONG_HL = 40
MIN_LONG = 15
MIN_SHORT = 3
SETS_EVENTS = ("world championship", "world grand prix", "world darts championship")
FORMAT_BUCKETS = (("first to 4 or less (bo7)", 1, 4), ("first to 5 (bo9)", 5, 5), ("first to 6 (bo11)", 6, 6),
                  ("first to 7-8 (bo13-15)", 7, 8), ("first to 9-10 (bo17-19)", 9, 10), ("first to 11+", 11, 99))
TREND_GROUPS = (("hot: +3 or more", 3, 99), ("warm: +1 to +3", 1, 3), ("steady: -1 to +1", -1, 1),
                ("cool: -3 to -1", -3, -1), ("cold: -3 or worse", -99, -3))


def _line(label, s) -> str:
    if not s["n"]:
        return f"  {label:28} no bets"
    return f"  {label:28} n{s['n']:<6} A/E {s['ae']:.2f} ROI {s['roi']:+6.1%} z {s['z']:+.1f}"


def _mc_scores(db):
    from .dartsmc import ensure
    ensure(db)
    idx = defaultdict(list)
    for day, tour, n1, s1, n2, s2 in db.execute(
            """SELECT day, tournament, p1_name, p1_score, p2_name, p2_score FROM mc_match
               WHERE winner > 0 AND p1_score IS NOT NULL AND p2_score IS NOT NULL"""):
        idx[frozenset((norm(n1), norm(n2)))].append((day, tour or "", s1, s2))
    return idx


def format_of(m, idx) -> str | None:
    """Format bucket for a Betfair match from the same match on Mastercaller (names + within a day)."""
    for day, tour, s1, s2 in idx.get(frozenset(m["p"]), []):
        if abs((date.fromisoformat(day) - date.fromisoformat(m["day"])).days) > 1:
            continue
        if any(e in tour.lower() for e in SETS_EVENTS):
            return "sets match"
        first_to = max(s1, s2)
        for label, lo, hi in FORMAT_BUCKETS:
            if lo <= first_to <= hi:
                return label
    return None


def attach_form(ms, mc_rows):
    """Per Betfair match: each player's recent and long-run average + counts (earlier days only)."""
    ds, dl = 0.5 ** (1 / SHORT_HL), 0.5 ** (1 / LONG_HL)
    ss, sw, ls, lw = (defaultdict(float) for _ in range(4))
    n = defaultdict(int)
    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(r[0], 1, j) for j, r in enumerate(mc_rows)]
    events.sort()
    out = [dict(m) for m in ms]
    for _, kind, k in events:
        if kind == 0:
            tr = []
            for p in out[k]["p"]:
                ok = n[p] >= MIN_LONG and sw[p] > 0 and lw[p] > 0
                tr.append((ss[p] / sw[p] - ls[p] / lw[p]) if ok else None)
            out[k]["trend"] = tr
        else:
            _, n1, a1, n2, a2 = mc_rows[k][:5]
            for name, avg in ((norm(n1), a1), (norm(n2), a2)):
                ss[name] = ss[name] * ds + avg
                sw[name] = sw[name] * ds + 1
                ls[name] = ls[name] * dl + avg
                lw[name] = lw[name] * dl + 1
                n[name] += 1
    return out


def report(rows, idx) -> str:
    out = ["DARTS - MATCH LENGTH and FORM TREND (back every runner in the group, 2% commission)", ""]

    # ---- 4) match length
    fmt_rows = [(format_of(m, idx), m) for m in rows]
    linked = [(f, m) for f, m in fmt_rows if f]
    out.append(f"4) MATCH LENGTH - Betfair matches with a format from Mastercaller: {len(linked)} of {len(rows)} "
               f"({len(linked) / len(rows):.0%})")
    labels = [b[0] for b in FORMAT_BUCKETS] + ["sets match"]
    for side in ("favourite", "underdog"):
        out.append(f"  {side.upper()}S (by the last pre-play price) - at the opening price / at the last price")
        for lab in labels:
            sel = []
            for f, m in linked:
                if f != lab or not (m["pre"][0] and m["pre"][1]) or m["pre"][0] == m["pre"][1]:
                    continue
                fav = 0 if m["pre"][0] < m["pre"][1] else 1
                i = fav if side == "favourite" else 1 - fav
                sel.append((m["open"][i], m["pre"][i], m["won"][i], m["day"]))
            so = stats([(o, w) for o, _, w, _ in sel])
            sp = stats([(p, w) for _, p, w, _ in sel])
            if so["n"] or sp["n"]:
                years = sorted({d[:4] for *_, d in sel})
                per = " ".join(f"{y[2:]}:{stats([(p, w) for _, p, w, d in sel if d.startswith(y)])['ae']:.2f}"
                               for y in years)
                out.append(f"    {lab:26} n{sp['n']:<5} A/E open {so['ae']:.2f} last {sp['ae']:.2f} "
                           f"ROI last {sp['roi']:+6.1%} z {sp['z']:+.1f} | {per}")
    out.append("")

    # ---- 5) form trend
    out.append(f"5) FORM TREND - recent average (half-life {SHORT_HL} matches) minus long-run ({LONG_HL}), "
               f"players with {MIN_LONG}+ earlier matches")
    have = [m for m in rows if any(t is not None for t in m["trend"])]
    out.append(f"  Betfair matches with a trend for at least one player: {len(have)} of {len(rows)}")
    for when, lab in (("open", "OPENING"), ("pre", "LAST PRE-PLAY")):
        out.append(f"  backed at the {lab} price")
        for g, lo, hi in TREND_GROUPS:
            sel = [(m[when][i], m["won"][i]) for m in rows for i in (0, 1)
                   if m["trend"][i] is not None and lo <= m["trend"][i] < hi]
            out.append("  " + _line(g, stats(sel)))
    out.append("  BY YEAR - A/E at opening / last price (n)")
    for g, lo, hi in TREND_GROUPS:
        parts = []
        for y in sorted({m["day"][:4] for m in have}):
            sel = [(m["open"][i], m["pre"][i], m["won"][i]) for m in rows if m["day"].startswith(y)
                   for i in (0, 1) if m["trend"][i] is not None and lo <= m["trend"][i] < hi]
            so, sp = stats([(o, w) for o, _, w in sel]), stats([(p, w) for _, p, w in sel])
            if so["n"]:
                parts.append(f"{y[2:]}:{so['ae']:.2f}/{sp['ae']:.2f}({so['n']})")
        out.append(f"    {g:20} " + " ".join(parts))
    out.append("  TREND GAP (this player's trend minus his opponent's), at the last pre-play price")
    for g, lo, hi in (("gap +4 or more", 4, 99), ("gap +2 to +4", 2, 4), ("gap -2 to +2", -2, 2),
                      ("gap -4 to -2", -4, -2), ("gap -4 or worse", -99, -4)):
        sel = [(m["pre"][i], m["won"][i]) for m in rows for i in (0, 1)
               if m["trend"][0] is not None and m["trend"][1] is not None
               and lo <= m["trend"][i] - m["trend"][1 - i] < hi]
        out.append("  " + _line(g, stats(sel)))
    return "\n".join(out)


def run(db) -> str:
    from .dartsavg import _mc_rows
    from .dartself import matches
    ms = matches(db)
    if not ms:
        return "No darts matches yet - run dartsbfdl first."
    mc = _mc_rows(db)
    nm = name_map({p for m in ms for p in m["p"]}, {norm(x) for r in mc for x in (r[1], r[3])})
    for m in ms:
        m["p"] = [nm.get(p, p) for p in m["p"]]
    return report(attach_form(ms, mc), _mc_scores(db))
