"""Darts 'unlucky losers': does the market over-react to a result that was nearly the other way?

We have no scores, so 'how close was it' comes from the in-play price path (dbf_ip, one price a minute):
  unlucky loser   - lost, but traded at UNLUCKY or shorter in-play (the market had him a big favourite)
  close loser     - lost, in-play low between UNLUCKY and 2.0
  beaten loser    - lost, never shorter than 2.0 in-play
  lucky winner    - won, but traded at LUCKY or bigger in-play
  comfy winner    - won, never bigger than LUCKY
Then: how does each group do in the player's NEXT match (within NEXT_DAYS), at the opening and last pre-play price.
A/E > 1 in every year for unlucky losers (and not for beaten losers) = the market marks near-misses down too far.
Same match filters as dartsmkt/dartself (singles, 2 runners, nobody withdrawn, no test markets, 2019 to today)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from .dartself import norm
from .dartsmkt import stats

UNLUCKY = 1.30
LUCKY = 3.0
NEXT_DAYS = 21
GROUPS = ("unlucky loser", "close loser", "beaten loser", "lucky winner", "comfy winner")


def load(db) -> list[dict]:
    """One row per player per match, time order, with that runner's in-play low/high."""
    sql = """SELECT m.market_id, m.day, COALESCE(m.inplay_at, m.sched), r.name, r.won, r.open, r.pre,
                    ip.lo, ip.hi
             FROM dbf m JOIN dbf_run r USING (market_id)
             LEFT JOIN (SELECT market_id, sel, MIN(ltp) lo, MAX(ltp) hi FROM dbf_ip GROUP BY 1, 2) ip
                    ON ip.market_id = r.market_id AND ip.sel = r.sel
             WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'
               AND m.day >= '2019-01-01' AND m.day <= date('now')
               AND m.market_id NOT IN (SELECT market_id FROM dbf_run WHERE won=-1)
               AND m.market_id IN (SELECT market_id FROM dbf_run GROUP BY market_id HAVING COUNT(*) = 2)
             ORDER BY 3, 1"""
    cols = ("market_id", "day", "t", "name", "won", "open", "pre", "lo", "hi")
    return [dict(zip(cols, r), player=norm(r[3])) for r in db.execute(sql)]


def group(row) -> str | None:
    """Which kind of result this was (None if there's no in-play path to judge it by)."""
    lo, hi = row["lo"], row["hi"]
    if lo is None or hi is None:
        return None
    if row["won"]:
        return "lucky winner" if hi >= LUCKY else "comfy winner"
    if lo <= UNLUCKY:
        return "unlucky loser"
    return "close loser" if lo < 2.0 else "beaten loser"


def next_matches(rows) -> list[tuple[str, dict]]:
    """(group of the previous result, the next match row) for every player whose previous match is in range."""
    last = {}
    out = []
    for r in rows:
        p = last.get(r["player"])
        if p and p["market_id"] != r["market_id"]:
            gap = (date.fromisoformat(r["day"]) - date.fromisoformat(p["day"])).days
            g = group(p)
            if g and 0 <= gap <= NEXT_DAYS:
                out.append((g, r))
        last[r["player"]] = r
    return out


def _line(label, s) -> str:
    if not s["n"]:
        return f"  {label:24} no bets"
    return f"  {label:24} n{s['n']:<6} wins {s['wins']:<5} A/E {s['ae']:.2f} ROI {s['roi']:+6.1%} z {s['z']:+.1f}"


def run(db) -> str:
    rows = load(db)
    pairs = next_matches(rows)
    if not pairs:
        return "No darts matches with in-play paths yet - run dartsbfdl first."
    out = [f"DARTS 'UNLUCKY LOSERS' - next match after each kind of result (within {NEXT_DAYS} days)",
           f"unlucky loser = lost after trading {UNLUCKY:.2f} or shorter in-play · lucky winner = won after "
           f"trading {LUCKY:.1f}+ · {len(pairs)} next matches", ""]
    for when, label in (("open", "OPENING"), ("pre", "LAST PRE-PLAY")):
        out.append(f"NEXT MATCH, backed at the {label} price")
        for g in GROUPS:
            out.append(_line(g, stats([(r[when], r["won"]) for gg, r in pairs if gg == g])))
        out.append("")
    years = sorted({r["day"][:4] for _, r in pairs})
    out.append("BY YEAR - A/E at opening / last pre-play price (n)")
    for g in GROUPS:
        parts = []
        for y in years:
            sel = [r for gg, r in pairs if gg == g and r["day"].startswith(y)]
            so, sp = stats([(r["open"], r["won"]) for r in sel]), stats([(r["pre"], r["won"]) for r in sel])
            if so["n"]:
                parts.append(f"{y[2:]}:{so['ae']:.2f}/{sp['ae']:.2f}({so['n']})")
        out.append(f"  {g:14} " + " ".join(parts))
    out.append("")
    out.append("UNLUCKY LOSERS by how short they traded (next match, opening price)")
    out += _depth(rows)
    return "\n".join(out)


def _depth(rows) -> list[str]:
    """Unlucky losers split by how short they got in-play (1.01-1.10 = 'had it won')."""
    last, buckets = {}, defaultdict(list)
    for r in rows:
        p = last.get(r["player"])
        if p and p["market_id"] != r["market_id"] and group(p) == "unlucky loser":
            gap = (date.fromisoformat(r["day"]) - date.fromisoformat(p["day"])).days
            if 0 <= gap <= NEXT_DAYS:
                b = "1.01-1.10" if p["lo"] < 1.10 else "1.10-1.20" if p["lo"] < 1.20 else "1.20-1.30"
                buckets[b].append((r["open"], r["won"]))
        last[r["player"]] = r
    return [_line(f"in-play low {b}", stats(buckets[b])) for b in ("1.01-1.10", "1.10-1.20", "1.20-1.30")]


# ---------------------------------------------------------------- the stats version (Mastercaller averages)

STAT_GROUPS = ("lost, avg 3+ higher", "lost, avg 0-3 higher", "lost, avg lower",
               "won, avg lower", "won, avg 0-3 higher", "won, avg 3+ higher")


def stat_group(won: bool, diff: float) -> str:
    """diff = own 3-dart average minus opponent's in the previous match."""
    if won:
        return "won, avg lower" if diff < 0 else "won, avg 0-3 higher" if diff < 3 else "won, avg 3+ higher"
    return "lost, avg lower" if diff < 0 else "lost, avg 0-3 higher" if diff < 3 else "lost, avg 3+ higher"


def mc_timelines(db) -> dict:
    """player (normalised name) -> his Mastercaller matches in order: (day, time, tournament, opp, won, diff)."""
    from .dartsmc import ensure as mc_ensure
    mc_ensure(db)
    tl = defaultdict(list)
    for day, tm, tour, n1, a1, n2, a2, w in db.execute(
            "SELECT day, time, tournament, p1_name, p1_avg, p2_name, p2_avg, winner FROM mc_match WHERE winner > 0"):
        d = (a1 - a2) if a1 and a2 else None
        tl[norm(n1)].append((day, tm or "", tour, norm(n2), w == 1, d))
        tl[norm(n2)].append((day, tm or "", tour, norm(n1), w == 2, -d if d is not None else None))
    for v in tl.values():
        v.sort(key=lambda x: (x[0], x[2], x[1]))
    return tl


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def previous_mc(tl, player: str, opp: str, day: str):
    """The player's Mastercaller match before this Betfair match. If the Betfair match itself is on Mastercaller
    (same opponent, within a day), take the one just before it - that handles earlier rounds the same day."""
    t = tl.get(player)
    if not t:
        return None, False
    twin = next((i for i, x in enumerate(t) if x[3] == opp and abs(_days(x[0], day)) <= 1), None)
    if twin is not None:
        return (t[twin - 1] if twin > 0 else None), True
    before = [x for x in t if x[0] < day]
    return (before[-1] if before else None), False


def _mapped(db):
    """Betfair rows with 'player' translated to the Mastercaller spelling where one is found, + timelines."""
    from .dartself import name_map
    rows = load(db)
    tl = mc_timelines(db)
    nm = name_map({r["player"] for r in rows}, set(tl))
    for r in rows:
        r["player"] = nm.get(r["player"], r["player"])
    return rows, tl


def run_stats(db) -> str:
    rows, tl = _mapped(db)
    if not tl:
        return "No Mastercaller matches yet - run dartsmcdl first."
    # Betfair match -> both runners; opponent of each
    by = defaultdict(list)
    for r in rows:
        by[r["market_id"]].append(r)
    pairs, linked, total = [], 0, 0
    for rs in by.values():
        if len(rs) != 2:
            continue
        total += 1
        found = False
        for me, opp in ((rs[0], rs[1]), (rs[1], rs[0])):
            prev, twin = previous_mc(tl, me["player"], opp["player"], me["day"])
            found = found or twin
            if prev and prev[5] is not None and 0 <= _days(prev[0], me["day"]) <= NEXT_DAYS:
                pairs.append((stat_group(prev[4], prev[5]), me))
        linked += found
    out = ["DARTS 'UNLUCKY LOSERS' - STATS VERSION (Mastercaller 3-dart averages)",
           f"Betfair matches found on Mastercaller: {linked} of {total} ({linked / total:.0%})" if total else "",
           f"previous match within {NEXT_DAYS} days with both averages: {len(pairs)} next matches", ""]
    if total and linked / total < 0.6:
        out += ["⚠ under 60% of Betfair matches link to Mastercaller - names don't match well; treat with care.", ""]
    for when, label in (("open", "OPENING"), ("pre", "LAST PRE-PLAY")):
        out.append(f"NEXT MATCH, backed at the {label} price (group = how the previous match went)")
        for g in STAT_GROUPS:
            out.append(_line(g, stats([(r[when], r["won"]) for gg, r in pairs if gg == g])))
        out.append("")
    years = sorted({r["day"][:4] for _, r in pairs})
    out.append("BY YEAR - A/E at opening / last pre-play price (n)")
    for g in STAT_GROUPS:
        parts = []
        for y in years:
            sel = [r for gg, r in pairs if gg == g and r["day"].startswith(y)]
            so, sp = stats([(r["open"], r["won"]) for r in sel]), stats([(r["pre"], r["won"]) for r in sel])
            if so["n"]:
                parts.append(f"{y[2:]}:{so['ae']:.2f}/{sp['ae']:.2f}({so['n']})")
        out.append(f"  {g:20} " + " ".join(parts))
    return "\n".join(out)


def links_report(db, top: int = 25) -> str:
    """Why do Betfair matches fail to link to Mastercaller? Per year: share of Betfair matches where both names
    exist in Mastercaller at all, and where the match itself is found (same opponent within a day). Then the
    most common Betfair names Mastercaller has never heard of, with the closest Mastercaller name."""
    import difflib
    from collections import Counter

    rows, tl = _mapped(db)
    if not tl:
        return "No Mastercaller matches yet - run dartsmcdl first."
    by = defaultdict(list)
    for r in rows:
        by[r["market_id"]].append(r)
    per = defaultdict(lambda: [0, 0, 0])
    weekday = defaultdict(lambda: [0, 0])
    missing = Counter()
    unlinked_events = Counter()
    for rs in by.values():
        if len(rs) != 2:
            continue
        a, b = rs
        y = a["day"][:4]
        per[y][0] += 1
        known = a["player"] in tl and b["player"] in tl
        per[y][1] += known
        _, twin = previous_mc(tl, a["player"], b["player"], a["day"])
        per[y][2] += twin
        for r in rs:
            if r["player"] not in tl:
                missing[r["name"]] += 1
        if not twin and known:
            unlinked_events[a["day"][:7]] += 1
        wd = date.fromisoformat(a["day"]).strftime("%a")
        weekday[wd][0] += 1
        weekday[wd][1] += twin
    out = ["BETFAIR <-> MASTERCALLER LINKING",
           "  year  betfair matches  both names known  match itself found"]
    for y in sorted(per):
        n, k, t = per[y]
        out.append(f"  {y}  {n:15}  {k / n:16.0%}  {t / n:18.0%}")
    names = list(tl)
    out += ["", f"MOST COMMON BETFAIR NAMES NOT IN MASTERCALLER (Betfair matches · closest Mastercaller name)"]
    for name, c in missing.most_common(top):
        close = difflib.get_close_matches(norm(name), names, n=1, cutoff=0.75)
        out.append(f"  {c:5} · {name}" + (f"  ->  '{close[0]}'?" if close else ""))
    out.append(f"  ({len(missing)} different Betfair names never seen on Mastercaller, "
               f"{sum(missing.values())} runner appearances)")
    out += ["", "MONTHS WITH MOST 'both names known but match not found' (date or coverage gaps)"]
    out += [f"  {m}: {c}" for m, c in unlinked_events.most_common(8)]
    out += ["", "BY WEEKDAY: Betfair matches (share found on Mastercaller) - MODUS runs Mon-Thu"]
    out.append("  " + "  ".join(f"{d} {weekday[d][0]}({weekday[d][1] / weekday[d][0]:.0%})"
                                for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun") if weekday[d][0]))
    return "\n".join(out)
