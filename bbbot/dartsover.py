"""Darts: does the market OVER-react to loud, one-off things? (data we already have; read-only)

1) ONE BIG GAME  - the player's last match average minus his long-run average (before that match). A one-off
                   spike / slump, measured on Mastercaller matches on EARLIER days only.
2) TITLE WINNERS - won his last tournament (or lost the final) within TITLE_DAYS.
3) HEAD-TO-HEAD  - one player has dominated their earlier meetings (4+ meetings, 75%+ won).
4) BIG-STAGE NAMES - STAGE_MIN+ earlier matches at TV events, against a player with few: as favourite / underdog.
5) IN-PLAY PANIC - pre-match favourite (last price <= FAV_MAX) whose in-play price reached DRIFT_TO or more:
                   backed at the first minute it got there, and 2 / 5 minutes later (could you still get it?).
Back every runner in a group; 2% commission; A/E > 1 = the price was too big (the market over-reacted against
him), < 1 = too small. Split by year so an effect has to hold in every era."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .dartself import norm
from .dartsmkt import stats

TITLE_DAYS = 21
NEXT_DAYS = 21
STAGE_MIN = 30
FAV_MAX = 1.6
DRIFT_TO = (2.5, 3.0, 4.0)
TV_WORDS = ("world championship", "premier league", "matchplay", "grand prix", "grand slam", "uk open", "masters",
            "players championship finals", "european championship", "world series", "world cup")
LONG_HL = 40


def _line(label, s) -> str:
    if not s["n"]:
        return f"  {label:34} no bets"
    return f"  {label:34} n{s['n']:<6} A/E {s['ae']:.2f} ROI {s['roi']:+6.1%} z {s['z']:+.1f}"


def _years(sel, idx) -> str:
    ys = sorted({r[0][:4] for r in sel})
    return " ".join(f"{y[2:]}:{stats([(r[idx], r[-1]) for r in sel if r[0].startswith(y)])['ae']:.2f}" for y in ys)


def _block(out, title, groups):
    """groups: [(label, [(day, open, pre, won)])] -> lines at open / last price + years at last price."""
    out.append(title)
    for lab, sel in groups:
        so = stats([(o, w) for _, o, _, w in sel])
        sp = stats([(p, w) for _, _, p, w in sel])
        if not sp["n"]:
            out.append(f"  {lab:34} no bets")
            continue
        out.append(f"  {lab:34} n{sp['n']:<6} A/E open {so['ae']:.2f} last {sp['ae']:.2f} ROI last {sp['roi']:+6.1%} "
                   f"z {sp['z']:+.1f} | {_years(sel, 2)}")
    out.append("")


def mc_history(db):
    """player -> his Mastercaller matches in order with: day, tournament, round, opponent, won, own avg,
    deviation from his long-run average BEFORE that match, stage flag."""
    from .dartsmc import ensure
    ensure(db)
    rows = db.execute("""SELECT day, time, tournament, round, p1_name, p1_avg, p2_name, p2_avg, winner FROM mc_match
                         WHERE winner > 0 ORDER BY day, tournament, time""").fetchall()
    dec = 0.5 ** (1 / LONG_HL)
    ls, lw = defaultdict(float), defaultdict(float)
    hist = defaultdict(list)
    for day, tm, tour, rnd, n1, a1, n2, a2, w in rows:
        stage = any(x in (tour or "").lower() for x in TV_WORDS)
        for me, my, opp, won in ((norm(n1), a1, norm(n2), w == 1), (norm(n2), a2, norm(n1), w == 2)):
            dev = (my - ls[me] / lw[me]) if (my and lw[me] >= 5) else None
            hist[me].append({"day": day, "tour": tour or "", "round": (rnd or "").lower(), "opp": opp, "won": won,
                             "avg": my, "dev": dev, "stage": stage})
            if my:
                ls[me] = ls[me] * dec + my
                lw[me] = lw[me] * dec + 1
    return hist


LAG = 0  # leak check: only Mastercaller matches more than LAG days before the Betfair match count


def _before(h, day):
    """His matches strictly before `day` minus LAG days (a list in date order)."""
    if LAG:
        day = (date.fromisoformat(day) - timedelta(days=LAG)).isoformat()
    lo, hi = 0, len(h)
    while lo < hi:
        mid = (lo + hi) // 2
        if h[mid]["day"] < day:
            lo = mid + 1
        else:
            hi = mid
    return h[:lo]


def _days(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def report(db) -> str:
    from .dartsluck import _mapped
    rows, _ = _mapped(db)
    hist = mc_history(db)
    by = defaultdict(list)
    for r in rows:
        by[r["market_id"]].append(r)
    pairs = [v for v in by.values() if len(v) == 2 and v[0]["open"] and v[1]["open"] and v[0]["pre"] and v[1]["pre"]]
    out = [f"DARTS - DOES THE MARKET OVER-REACT? ({len(pairs)} Betfair matches, 2% commission)"]
    if LAG:
        out.append(f"LEAK CHECK: only Mastercaller matches {LAG}+ days before the Betfair match count")
    out += duplicates(db) + twin_diagnostic(db) + [""]

    spike, title, h2h, stage = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for a, b in pairs:
        ha, hb = _before(hist.get(a["player"], []), a["day"]), _before(hist.get(b["player"], []), b["day"])
        for me, opp, hm, ho in ((a, b, ha, hb), (b, a, hb, ha)):
            # twin guard: drop any record of THIS pair within 2 days - it may be this very match, dated differently
            hm = [x for x in hm if not (x["opp"] == opp["player"] and _days(x["day"], me["day"]) <= 2)]
            ho = [x for x in ho if not (x["opp"] == me["player"] and _days(x["day"], me["day"]) <= 2)]
            rec = (me["day"], me["open"], me["pre"], me["won"])
            # 1) one big game
            if hm and hm[-1]["dev"] is not None and _days(hm[-1]["day"], me["day"]) <= NEXT_DAYS:
                d = hm[-1]["dev"]
                g = ("last game 8+ above his usual" if d >= 8 else "last game 4-8 above" if d >= 4 else
                     "last game within 4" if d > -4 else "last game 4-8 below" if d > -8 else
                     "last game 8+ below his usual")
                spike[g].append(rec)
            # 2) title winners / beaten finalists
            if hm and hm[-1]["round"] == "final" and _days(hm[-1]["day"], me["day"]) <= TITLE_DAYS:
                title["won his last tournament" if hm[-1]["won"] else "lost his last final"].append(rec)
            # 3) head-to-head
            met = [x for x in hm if x["opp"] == opp["player"]]
            if len(met) >= 4:
                share = sum(x["won"] for x in met) / len(met)
                if share >= 0.75:
                    h2h["dominant in head-to-head (75%+)"].append(rec)
                elif share <= 0.25:
                    h2h["dominated in head-to-head (25%-)"].append(rec)
            # 4) big-stage names v players with little stage time
            sm, so_ = sum(x["stage"] for x in hm), sum(x["stage"] for x in ho)
            if sm >= STAGE_MIN and so_ < 5:
                fav = me["pre"] < opp["pre"]
                stage["stage name as favourite" if fav else "stage name as underdog"].append(rec)
                (stage["their opponent (little stage time)"]).append((opp["day"], opp["open"], opp["pre"], opp["won"]))

    order = lambda d, keys: [(k, d.get(k, [])) for k in keys]  # noqa: E731
    _block(out, "1) ONE BIG GAME - his last average against his long-run average (next match within 21 days)",
           order(spike, ["last game 8+ above his usual", "last game 4-8 above", "last game within 4",
                         "last game 4-8 below", "last game 8+ below his usual"]))
    _block(out, f"2) TITLE WINNERS - next match within {TITLE_DAYS} days of a final",
           order(title, ["won his last tournament", "lost his last final"]))
    _block(out, "3) HEAD-TO-HEAD - 4+ earlier meetings", order(h2h, ["dominant in head-to-head (75%+)",
                                                                    "dominated in head-to-head (25%-)"]))
    _block(out, f"4) BIG-STAGE NAMES ({STAGE_MIN}+ TV matches) against players with under 5",
           order(stage, ["stage name as favourite", "stage name as underdog", "their opponent (little stage time)"]))
    out += inplay_panic(db)
    return "\n".join(out)


def inplay_panic(db) -> list[str]:
    """Pre-match favourites who drift in-play: back at the first minute their price reaches X, and 2 / 5 min later."""
    sql = """SELECT m.market_id, m.day, r.sel, r.pre, r.won FROM dbf m JOIN dbf_run r USING (market_id)
             WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.inplay_at IS NOT NULL AND m.event NOT LIKE '%- test%'
               AND r.pre IS NOT NULL AND r.pre <= ? AND r.won IN (0, 1)
               AND m.market_id IN (SELECT market_id FROM dbf_run GROUP BY market_id HAVING COUNT(*) = 2)"""
    favs = db.execute(sql, (FAV_MAX,)).fetchall()
    paths = defaultdict(list)
    for mid, sel, minute, ltp in db.execute("SELECT market_id, sel, minute, ltp FROM dbf_ip ORDER BY minute"):
        paths[(mid, sel)].append((minute, ltp))
    out = [f"5) IN-PLAY PANIC - pre-match favourites (last price {FAV_MAX} or shorter) whose in-play price drifted",
           "   backed at the first minute it reached the level, and at the price 2 and 5 minutes later"]
    for level in DRIFT_TO:
        at, at2, at5 = [], [], []
        for mid, day, sel, pre, won in favs:
            p = paths.get((mid, sel))
            if not p:
                continue
            hit = next((i for i, (_, x) in enumerate(p) if x >= level), None)
            if hit is None:
                continue
            m0 = p[hit][0]
            at.append((day, p[hit][1], p[hit][1], won))
            for lag, dst in ((2, at2), (5, at5)):
                later = next((x for mm, x in p[hit:] if mm >= m0 + lag), None)
                if later and later < 1000:
                    dst.append((day, later, later, won))
        out.append(f"  drifted to {level:.1f}+:")
        for lab, sel in (("at the first minute", at), ("2 minutes later", at2), ("5 minutes later", at5)):
            s = stats([(o, w) for _, o, _, w in sel])
            out.append(("  " + _line(lab, s)) + (f" | {_years(sel, 1)}" if s["n"] else ""))
    out.append("  (A/E > 1 = the in-play market over-reacted against the favourite; one price a minute, no score)")
    return out


def run(db) -> str:
    return report(db)


def duplicates(db) -> list[str]:
    """Same two players, same tournament and round, stored under different days (day page v results page)."""
    n = db.execute("""SELECT COUNT(*) FROM (SELECT tournament, round, p1, p2 FROM mc_match GROUP BY 1, 2, 3, 4
                      HAVING COUNT(DISTINCT day) > 1)""").fetchone()[0]
    tot = db.execute("SELECT COUNT(*) FROM mc_match").fetchone()[0]
    return [f"Mastercaller matches stored twice under different days: {n} of {tot}"]


def twin_diagnostic(db) -> list[str]:
    """How often is a Betfair match ALSO on Mastercaller with an EARLIER date (the leak)?"""
    from .dartsluck import _mapped
    rows, _ = _mapped(db)
    hist = mc_history(db)
    by = defaultdict(list)
    for r in rows:
        by[r["market_id"]].append(r)
    n = earlier = same = 0
    for v in by.values():
        if len(v) != 2:
            continue
        a, b = v
        n += 1
        for x in hist.get(a["player"], []):
            if x["opp"] == b["player"] and abs(_days(x["day"], a["day"])) <= 2:
                if x["day"] < a["day"]:
                    earlier += 1
                elif x["day"] == a["day"]:
                    same += 1
                break
    return [f"Betfair matches whose own Mastercaller record is dated EARLIER (the leak): {earlier} of {n} "
            f"({earlier / n:.1%}); same day: {same}" if n else "no matches"]
