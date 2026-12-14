"""Darts IN-PLAY MOMENTUM tests. Read-only on darts.sqlite.

A. IS LEG MOMENTUM REAL? (Statorium leg by leg: who threw first, who won - mostly 2025-26)
   For every leg, the player throwing first: does he hold more often when he's just won the previous leg (a break,
   since throw alternates) than when he lost it? Compared with his OWN hold rate in the same match (leaving that
   leg out), so a player simply having a good day doesn't count as momentum. Control: the same comparison two legs
   back - if 'won 2 legs ago' shows the same lift, it's a good day, not momentum.

B. DOES THE IN-PLAY MARKET OVER-REACT TO SWINGS? (Betfair match odds, price every minute in play, 2019-26)
   A swing = a player's chance (1 / last traded price) moves SWING+ points between two traded minutes (a break of
   throw, usually). Bet at the NEXT traded price after the swing (a realistic delay), first qualifying swing per
   player per match: back the player who drifted (bets on the market having over-reacted) or the one who shortened
   (bets on it having under-reacted). A/E over 1 = that side is value."""
from __future__ import annotations

from collections import defaultdict

from .darts180 import _show

SWINGS = (0.10, 0.20, 0.30)
CAP = 20.0


# ---------------------------------------------------------------- A. leg momentum

def leg_rows(db):
    """match_id -> [(starter, winner)] in play order (1 = home, 0 = away)."""
    out = defaultdict(list)
    for mid, s, w in db.execute("""SELECT match_id, starter, winner FROM st_leg WHERE starter IN (0, 1)
                                   AND winner IN (0, 1) ORDER BY match_id, set_no, leg_no"""):
        out[mid].append((s, w))
    return out


def momentum(legs_by_match) -> list[str]:
    # cells: label -> [n, holds, expected holds (leave-one-out own hold rate in the match)]
    cells = defaultdict(lambda: [0, 0, 0.0])
    n_matches = 0
    for legs in legs_by_match.values():
        if len(legs) < 6:
            continue
        n_matches += 1
        holds = {0: [], 1: []}
        for k, (s, w) in enumerate(legs):
            holds[s].append((k, int(w == s)))
        tot = {p: (sum(h for _, h in v), len(v)) for p, v in holds.items()}
        for k, (s, w) in enumerate(legs):
            h_sum, h_n = tot[s]
            hold = int(w == s)

            def add(label, cond):
                """expected = his hold rate in this match leaving out this leg AND any of his own throws among the
                legs we condition on (otherwise 'he held 2 legs ago' would push his expected rate up by itself)."""
                drop = [k] + [j for j in cond if legs[j][0] == s]
                n = h_n - len(drop)
                if n < 2:
                    return
                exp = (h_sum - sum(int(legs[j][1] == s) for j in drop)) / n
                c = cells[label]
                c[0] += 1
                c[1] += hold
                c[2] += exp

            add("all legs", [])
            if k >= 1:
                add("just won the previous leg (broke)" if legs[k - 1][1] == s else "just lost the previous leg",
                    [k - 1])
            if k >= 2:
                add("control: won the leg 2 back (held)" if legs[k - 2][1] == s else
                    "control: lost the leg 2 back (broken)", [k - 2])
            if k >= 3:
                last3 = [legs[k - j][1] == s for j in (1, 2, 3)]
                if all(last3):
                    add("won the last 3 legs", [k - 1, k - 2, k - 3])
                if not any(last3):
                    add("lost the last 3 legs", [k - 1, k - 2, k - 3])
    out = ["A. IS LEG MOMENTUM REAL? - the player throwing first: holds v his own hold rate in that match "
           f"(that leg and the legs we look back at left out). {n_matches} matches (Statorium legs)",
           f"  {'situation':38}{'legs':>8}{'held':>9}{'expected':>10}{'lift':>8}"]
    for lab in ("all legs", "just won the previous leg (broke)", "just lost the previous leg",
                "control: won the leg 2 back (held)", "control: lost the leg 2 back (broken)",
                "won the last 3 legs", "lost the last 3 legs"):
        n, h, e = cells.get(lab, (0, 0, 0.0))
        if n:
            out.append(f"  {lab:38}{n:>8}{h / n:>9.1%}{e / n:>10.1%}{(h - e) / n * 100:>+7.1f}pt")
    out.append("  (lift after a break clearly above the control rows = momentum; about the same = just a good day, "
               "which the match price already moves with)")
    return out


# ---------------------------------------------------------------- B. in-play swings

def paths(db):
    """Yields (market_id, {"day", "pre": {sel: price}, "won": {sel: 0/1}, "path": {sel: [(minute, ltp)]}}) one
    market at a time (the in-play table is big - never all in memory)."""
    meta = {}
    for mid, day, sel, pre, won in db.execute(
            """SELECT m.market_id, m.day, r.sel, r.pre, r.won FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%' AND r.won IN (0, 1)
               AND m.day < '2027'"""):
        d = meta.setdefault(mid, {"day": day, "pre": {}, "won": {}})
        d["pre"][sel] = pre
        d["won"][sel] = won
    cur, path = None, defaultdict(list)

    def done(mid, path):
        d = meta.get(mid)
        if d and len(d["won"]) == 2 and sum(d["won"].values()) == 1 and path:
            return mid, {**d, "path": dict(path)}
        return None

    for mid, sel, minute, ltp in db.execute("SELECT market_id, sel, minute, ltp FROM dbf_ip ORDER BY market_id, sel, "
                                            "minute"):
        if mid != cur:
            if cur is not None and (r := done(cur, path)):
                yield r
            cur, path = mid, defaultdict(list)
        if ltp and mid in meta and sel in meta[mid]["won"]:
            path[sel].append((minute, ltp))
    if cur is not None and (r := done(cur, path)):
        yield r


def swings(mk) -> list[str]:
    g = defaultdict(list)
    n_used = n_mk = 0
    for mid, d in mk:
        n_mk += 1
        sels = list(d["won"])
        if any(not d["pre"].get(s) for s in sels):
            continue
        fav = min(sels, key=lambda s: d["pre"][s])
        used = False
        for sel in sels:
            path = d["path"].get(sel, [])
            if len(path) < 3:
                continue
            done = set()
            for i in range(1, len(path) - 1):
                (m0, l0), (m1, l1) = path[i - 1], path[i]
                if m1 - m0 > 2:
                    continue
                move = 1 / l1 - 1 / l0  # + = shortened, - = drifted
                entry_min, entry = path[i + 1]
                if entry_min - m1 > 3 or not (1.01 <= entry <= CAP):
                    continue
                for sw in SWINGS:
                    if abs(move) < sw or sw in done:
                        continue
                    done.add(sw)
                    used = True
                    side = "drifted" if move < 0 else "shortened"
                    role = "pre-match fav" if sel == fav else "pre-match dog"
                    when = "first 10 min" if m1 < 10 else "after 10 min"
                    b = (d["day"], entry, d["won"][sel])
                    g[(sw, side, "all")].append(b)
                    g[(sw, side, role)].append(b)
                    g[(sw, side, when)].append(b)
                    band = ("now odds-on" if entry < 2 else "now 2.0-3.0" if entry < 3 else "now 3.0-6.0" if entry < 6
                            else "now 6.0+")
                    g[(sw, side, band)].append(b)
        n_used += used
    out = ["", f"B. IN-PLAY SWINGS - back at the next traded price after a swing (first swing of each size per "
               f"player per match). Markets with a usable in-play path: {n_mk} · with a swing: {n_used}"]
    for sw in SWINGS:
        out.append("")
        out.append(f"SWING {sw * 100:.0f}+ points of chance in a minute or two:")
        for side in ("drifted", "shortened"):
            for grp in ("all", "pre-match fav", "pre-match dog", "first 10 min", "after 10 min",
                        "now odds-on", "now 2.0-3.0", "now 3.0-6.0", "now 6.0+"):
                bets = g.get((sw, side, grp))
                if bets:
                    out.append(_show(f"back the one who {side}: {grp}", bets))
    out.append("")
    out.append("  (backing who DRIFTED at A/E over 1 = the market over-reacts to swings - fade them; backing who "
               "SHORTENED at A/E over 1 = it under-reacts - follow them)")
    return out


def run(db) -> str:
    from .dartsstat import ensure
    ensure(db)
    out = ["DARTS IN-PLAY MOMENTUM", ""]
    lg = leg_rows(db)
    out += momentum(lg) if lg else ["A. no Statorium leg data yet"]
    out += swings(paths(db))
    return "\n".join(out)
