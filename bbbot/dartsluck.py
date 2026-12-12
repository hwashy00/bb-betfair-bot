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
