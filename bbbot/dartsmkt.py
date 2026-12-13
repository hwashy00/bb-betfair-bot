"""Darts market check (Betfair prices only, no model): is the darts match-odds market well calibrated, and is the
opening price better or worse than the last price before the off?

Reads darts.sqlite (safe while dartsbfdl is still writing - SQLite WAL lets readers in).
Bets counted: singles MATCH_ODDS with exactly 2 runners (Premier League 'Draw' markets out), 2019 to today, both players stood their ground (no withdrawn runner), no '- test' markets,
price 1.01-50. ROI = level stakes, 2% commission on winnings. A/E = wins / sum(1/price) (>1 = price too big).
z = (wins - expected) / sd. Split by year so an effect has to hold in every era."""
from __future__ import annotations

import math
from collections import defaultdict

COMM = 0.02
BANDS = ((1.01, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 10.0), (10.0, 50.0))


def rows(db) -> list[dict]:
    sql = """SELECT m.day, r.won, r.open, r.am10, r.pre, r.ticks FROM dbf_run r JOIN dbf m USING (market_id)
             WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'
               AND m.day >= '2019-01-01' AND m.day <= date('now')
               AND m.market_id NOT IN (SELECT market_id FROM dbf_run WHERE won=-1)
               AND m.market_id IN (SELECT market_id FROM dbf_run GROUP BY market_id HAVING COUNT(*) = 2)"""
    return [dict(zip(("day", "won", "open", "am10", "pre", "ticks"), r)) for r in db.execute(sql)]


def stats(bets: list[tuple[float, int]]) -> dict:
    """bets = [(price, won)] -> n, wins, ROI after commission, A/E, z."""
    bets = [(p, w) for p, w in bets if p and 1.01 <= p <= 50]
    n = len(bets)
    if not n:
        return {"n": 0, "wins": 0, "roi": 0.0, "ae": 0.0, "z": 0.0}
    wins = sum(w for _, w in bets)
    pnl = sum((p - 1) * (1 - COMM) if w else -1 for p, w in bets)
    exp = sum(1 / p for p, _ in bets)
    var = sum((1 / p) * (1 - 1 / p) for p, _ in bets)
    return {"n": n, "wins": wins, "roi": pnl / n, "ae": wins / exp, "z": (wins - exp) / math.sqrt(var) if var else 0.0}


def _line(label: str, s: dict) -> str:
    return f"  {label:26} n{s['n']:<6} wins {s['wins']:<5} A/E {s['ae']:.2f} ROI {s['roi']:+6.1%} z {s['z']:+.1f}"


def run(db) -> str:
    data = rows(db)
    if not data:
        return "No darts markets yet - run dartsbfdl first."
    years = sorted({r["day"][:4] for r in data})
    out = [f"DARTS MATCH ODDS - market check · {len(data)} runners, {data and min(r['day'] for r in data)} to "
           f"{max(r['day'] for r in data)}",
           "Back every runner in the group at that price, 2% commission. A/E > 1 = wins more than the price says.", ""]
    if len(data) < 2000:
        out += ["⚠ SMALL SAMPLE - treat everything below as a pipeline check, not a result.", ""]

    for when in ("open", "am10", "pre"):
        out.append(f"BY PRICE BAND - taking the {'opening price' if when == 'open' else '10am price' if when == 'am10' else 'last price before the off'}")
        for lo, hi in BANDS:
            s = stats([(r[when], r["won"]) for r in data if r[when] and lo <= r[when] < hi])
            if s["n"]:
                out.append(_line(f"{lo:.2f}-{hi:.2f}", s))
        out.append(_line("ALL", stats([(r[when], r["won"]) for r in data])))
        out.append("")

    out.append("PRICE MOVES open -> last before the off (who gets backed / drifts)")
    groups = defaultdict(list)
    for r in data:
        if not (r["open"] and r["pre"]):
            continue
        ch = r["pre"] / r["open"] - 1
        g = "shortened 10%+" if ch <= -0.10 else "drifted 10%+" if ch >= 0.10 else "steady (within 10%)"
        groups[g].append(r)
    for g in ("shortened 10%+", "steady (within 10%)", "drifted 10%+"):
        rs = groups.get(g, [])
        if not rs:
            continue
        out.append(_line(f"{g} @open", stats([(r["open"], r["won"]) for r in rs])))
        out.append(_line(f"{g} @pre", stats([(r["pre"], r["won"]) for r in rs])))
    both = [r for r in data if r["open"] and r["pre"]]
    if both:
        shorter = sum(r["pre"] < r["open"] for r in both) / len(both)
        out.append(f"  last price shorter than the opening price for {shorter:.0%} of runners")
    out.append("")

    if len(years) > 1:
        out.append("BY YEAR (every runner, opening price vs last price)")
        for y in years:
            ys = [r for r in data if r["day"].startswith(y)]
            out.append(_line(f"{y} open", stats([(r["open"], r["won"]) for r in ys])))
            out.append(_line(f"{y} pre", stats([(r["pre"], r["won"]) for r in ys])))
            fav = [r for r in ys if r["pre"] and r["pre"] < 2.0]
            out.append(_line(f"{y} pre favs <2.0", stats([(r["pre"], r["won"]) for r in fav])))
    return "\n".join(out)


def sharpness(db) -> str:
    """Is the opening-price weakness shrinking? Per year:
      LL open / LL pre - log loss of the opening and last pre-play prices (lower = more accurate)
      gap             - how much more accurate the last price is (bigger = more for an early model to find)
      moved           - share of runners whose price moved 10%+ from opening to the off
      short@open      - A/E at the OPENING price of runners that then shortened 10%+ (>1 = opening too big)
      drift@open      - same for runners that drifted 10%+ (<1 = opening too small)
    A shrinking gap and short@open/drift@open closing in on 1.00 = the market is sharpening at the open."""
    from .dartself import _avg_ll, market_prob, matches

    ms = [m for m in matches(db) if market_prob(m["open"]) and market_prob(m["pre"])]
    if not ms:
        return "No darts matches yet - run dartsbfdl first."
    data = rows(db)
    out = ["DARTS - IS THE OPENING PRICE GETTING SHARPER? (by year)",
           "  year  matches  LL open  LL pre   gap     moved  short@open  drift@open"]
    for y in sorted({m["day"][:4] for m in ms}):
        ym = [m for m in ms if m["day"].startswith(y)]
        lo = _avg_ll([(market_prob(m["open"]), m["won"][0]) for m in ym])
        lp = _avg_ll([(market_prob(m["pre"]), m["won"][0]) for m in ym])
        yr = [r for r in data if r["day"].startswith(y) and r["open"] and r["pre"]]
        sh = [r for r in yr if r["pre"] / r["open"] - 1 <= -0.10]
        dr = [r for r in yr if r["pre"] / r["open"] - 1 >= 0.10]
        moved = (len(sh) + len(dr)) / len(yr) if yr else 0
        s_ae = stats([(r["open"], r["won"]) for r in sh])["ae"]
        d_ae = stats([(r["open"], r["won"]) for r in dr])["ae"]
        out.append(f"  {y}  {len(ym):7}  {lo:.4f}   {lp:.4f}   {lo - lp:+.4f}  {moved:5.0%}  {s_ae:10.2f}  {d_ae:10.2f}")
    return "\n".join(out)
