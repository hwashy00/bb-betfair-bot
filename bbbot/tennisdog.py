"""Harry 2 Jan 2027: 'can we get over under lines - I'd like to test players that are underdogs but their playstyle counters villains - see if there
is an edge there'. Men's Challengers. 2026 IS NEVER READ (cut off in the query, as in tennisclash.py).

COUNTERS = on this surface (clay / not clay), in 2016-21, the underdog's type won 1+ point more often than the two ratings said against the
favourite's type, on 100+ matches. Learnt against RATINGS, never against prices, and fixed before any 2022-25 underdog was looked at.
(Seen already: the same match-ups on 2022-25 with favourites and underdogs lumped together, where the whole map came to nothing v Betfair.)

THE BET: the underdog at Betfair 2 hours before the start (over evens, 20/1 or shorter), one point on each, 2% commission on winnings.

JUDGED, written down before running, on 2022-25: he wins more often than the 2-hour price says (margin out) by more than the give or take on
BOTH halves of the tournaments, 100+ bets on each; AND a profit after commission overall; AND the busier half of the markets over 0 too,
because a quiet market can show an old price nobody could get. A pass earns ONE go at 2026.

OVERS, TO LOOK AT ONLY: does a countering underdog drag it out? Games played against the usual for that surface and favourite's chance
(learnt on 2016-21), next to all other underdogs. Retirements left out. It's not a bet: a bookie's line may already know.
LINES WE HOLD: how many Challenger matches have an over/under games market in the Betfair files fetched so far, with both sides priced."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date, timedelta

import numpy as np

from . import tennischall, tennissp
from .market2h import give_take
from .tennis import COMM, connect
from .tennisclash import CHECK, LEARN, LOCK, MIN_CELL, MORE, TYPES, build, slope
from .tennisstyle import games_of

EDGE, MAXP, MIN_N, BANDS = 0.01, 21.0, 100, (0.6, 0.7, 0.8)


def counters(rows: list[tuple]) -> dict:
    """{(clay, type, the type it counters): (points, matches)} from LEARN's years, against the ratings only."""
    use = [r for r in rows if LEARN[0] <= r[0] <= LEARN[1]]
    k = slope(np.array([r[4] for r in use], float))
    got = defaultdict(list)
    for _y, clay, sw, sl, gap, *_ in use:
        if sw != sl:
            over = 1 - 1 / (1 + math.exp(-k * gap))         # the winner did this much better than the ratings said
            got[(clay, sw, sl)].append(over)
            got[(clay, sl, sw)].append(-over)
    return {c: (float(np.mean(v)), len(v)) for c, v in got.items() if len(v) >= MIN_CELL and np.mean(v) >= EDGE}


def both_sides(defn: str, raw: str) -> bool:
    """Is there a line with a believable price on over AND under?"""
    side = {str(r.get("id")): str(r.get("name") or "").lower() for r in json.loads(defn).get("runners") or []}
    at = defaultdict(dict)
    for key, p in json.loads(raw).items():
        rid, hc = key.split("|")
        at[hc]["over" if "over" in side.get(rid, "") else "under"] = p
    return any(len(v) == 2 and min(v.values()) > 1 and 0.9 <= sum(1 / p for p in v.values()) <= 1.12 for v in at.values())


def lines_held(db, ms: list[dict]) -> str:
    """Over/under games markets already in tbf_mkt, for Challenger matches: how many have both sides priced."""
    n_all, lo, hi = db.execute("SELECT COUNT(*), MIN(day), MAX(day) FROM tbf_mkt WHERE mtype='COMBINED_TOTAL' AND day < ?", (LOCK,)).fetchone()
    if not n_all:
        return "  none fetched yet"
    a, b = (date.fromisoformat(lo) - timedelta(days=1)).isoformat(), (date.fromisoformat(hi) + timedelta(days=1)).isoformat()
    chall = {m["mk"][1] for m in ms if m["chall"] and m["mk"] and a <= m["day"] <= b}
    played = defaultdict(list)          # Betfair calls the match the same in both files, however it spells the players
    for mid, day, event in db.execute("SELECT market_id, day, event FROM tbf WHERE day >= ? AND day <= ?", (a, b)):
        if mid in chall:
            played[event].append(day)
    held, two_h, start, ticks = 0, 0, 0, []
    for day, event, defn, early, pre, tk in db.execute("SELECT day, event, defn, early, pre, ticks FROM tbf_mkt WHERE mtype='COMBINED_TOTAL' AND day < ?", (LOCK,)):
        if not any(abs((date.fromisoformat(d) - date.fromisoformat(day)).days) <= 1 for d in played.get(event, ())):
            continue
        held += 1
        ticks.append(tk or 0)
        two_h += both_sides(defn, early)
        start += both_sides(defn, pre)
    s = f"  {n_all} markets, all levels, {lo} to {hi} · {len(chall)} Challenger matches on Betfair in that time, {held} with a games market"
    return s + (f"\n  both sides of a line priced: 2 hours before {two_h}, at the start {start} · trades before the start: typically {np.median(ticks):.0f}" if held else "")


def report(rows: list[tuple], ms: list[dict]) -> str:
    told = counters(rows)
    out = ["CHALLENGER UNDERDOGS WHOSE STYLE COUNTERS THE FAVOURITE. 2026 was not read.", f"\n1. WHO COUNTERS WHO, from {LEARN[0]}-{LEARN[1] % 100} and the ratings only"]
    for clay in (True, False):
        got = sorted(((v, a, b) for (c, a, b), v in told.items() if c == clay), key=lambda x: -x[0][0])
        out.append(f"  {'clay' if clay else 'hard/grass'}: " + (" · ".join(f"{a.lower()} over {b.lower()} +{v[0] * 100:.1f}" for v, a, b in got) or "nobody"))
    bets, usual = [], defaultdict(list)
    for r, m in zip(rows, ms):
        mk, g = m["mk"], m["more"][len(MORE)]
        fair = tennissp._pair(mk[2], mk[3]) if mk else None     # the winner's chance 2 hours before
        if fair is None or fair == 0.5:
            continue
        box = (r[1], sum(max(fair, 1 - fair) >= b for b in BANDS))
        if LEARN[0] <= r[0] <= LEARN[1]:
            if not math.isnan(g):
                usual[box].append(g)
        elif CHECK[0] <= r[0] <= CHECK[1]:
            won = fair < 0.5
            dog, fav, price, q = (r[2], r[3], mk[2], fair) if won else (r[3], r[2], mk[3], 1 - fair)
            if 2 < price <= MAXP:
                bets.append((r[0], won, q, price, mk[6] or 0, (r[1], dog, fav) in told, r[6], g, box))
    if not bets or not told:
        return "\n".join(out + ["\nNo bets to look at."])
    yr, won, q, price, ticks, yes = (np.array(c, float) for c in list(zip(*bets))[:6])
    yes, ev = yes > 0.5, np.array([b[6] for b in bets], object)
    half = np.array([int(hashlib.md5(e.split("|")[0].encode()).hexdigest(), 16) % 2 == 0 for e in ev], bool)
    pts, pl = won - q, np.where(won > 0.5, (price - 1) * (1 - COMM), -1.0)

    def row(lab, k):
        if k.sum() < 30:
            return f"  {lab}: too few ({int(k.sum())})"
        return (f"  {lab}: {int(k.sum())} bets, {int(won[k].sum())} won v {q[k].sum():.0f} by the price · {pts[k].mean() * 100:+.1f} points (give or take {give_take(pts[k], ev[k]) * 100:.1f})"
                f" · profit {pl[k].mean():+.1%} (give or take {give_take(pl[k], ev[k]):.1%})")
    busy = ticks >= np.median(ticks[yes]) if yes.any() else yes
    out += [f"\n2. BACKING THEM 2 HOURS BEFORE, {CHECK[0]}-{CHECK[1] % 100}. 'points' = won more often than the price said", row("COUNTERS THE FAVOURITE", yes),
            row("  one half of tournaments", yes & half), row("  the other half", yes & ~half), row("  busier markets", yes & busy), row("  quieter markets", yes & ~busy),
            row("ALL OTHER UNDERDOGS", ~yes)]
    out.append("  by year, points: " + " · ".join(f"{int(y)} {pts[yes & (yr == y)].mean() * 100:+.1f} (n{int((yes & (yr == y)).sum())})" for y in sorted(set(yr)) if (yes & (yr == y)).any()))
    avg = {b: float(np.mean(v)) for b, v in usual.items() if len(v) >= MIN_CELL}
    more = np.array([b[7] - avg.get(b[8], math.nan) for b in bets], float)
    ok = ~np.isnan(more)
    out.append("\n3. OVERS, to look at only: games played against the usual for that surface and price")
    for lab, k in (("counters the favourite", yes & ok), ("all other underdogs", ~yes & ok)):
        out.append(f"  {lab}: " + (f"{more[k].mean():+.2f} games (give or take {give_take(more[k], ev[k]):.2f}, n{int(k.sum())})" if k.sum() >= 30 else "too few"))
    out.append("\nJUDGED:")
    hs = [yes & half, yes & ~half]
    if min(k.sum() for k in hs) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({' and '.join(str(int(k.sum())) for k in hs)}; needs {MIN_N} on each half)")
    else:
        t = [pts[k].mean() > give_take(pts[k], ev[k]) for k in hs]
        b, money = pts[yes & busy].mean() > 0, pl[yes].mean() > 0
        w = lambda z: "yes" if z else "NO"  # noqa: E731
        out.append(f"  {'PASSED' if all(t) and b and money else 'FAILED'} · won more than the price said by more than the give or take: one half {w(t[0])}, the other {w(t[1])} · "
                   f"profit after commission {w(money)} · busier markets over 0 {w(b)}")
    return "\n".join(out)


def run(base, get=None) -> str:
    db = connect(tennissp.best_file(base))
    db.create_function("games", 1, games_of)
    tennischall.fetch(db, get)
    print("  reading every men's result up to the end of 2025", flush=True)
    ms = tennischall.matches(db, before=LOCK, more=(*MORE, "games(score)"))
    print("  working out styles, a day at a time", flush=True)
    also: list = []
    rows, _save, _latest = build(ms, also)
    if sum(LEARN[0] <= r[0] <= LEARN[1] for r in rows) < 500:
        return f"Not enough matches with styles ({len(rows)}). Levels: {dict(Counter(m['level'] for m in ms).most_common(8))}"
    return report(rows, also) + "\n\n4. OVER/UNDER GAMES LINES WE HOLD (Betfair's free files)\n" + lines_held(db, ms)
