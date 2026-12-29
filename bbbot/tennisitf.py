"""Harry 29 Dec: 'let's test ITF' - step one, A LOOK ONLY: how much ITF tennis can we actually test on?

ITF is the bottom rung (men M15 / M25; women W15 up to W100). Nothing is judged here and no bet is counted - it only says which grades
have enough matches with a real Betfair price to be worth a test.

Results: Sackmann's archive, men's 'futures' files and women's 'qual_itf' files (table tit, same columns as ts; one file at a time, each
remembered in tit_files, so it is safe to stop and start and never holds a year's worth in memory - small server).
Betfair: tbf already holds every singles match (bftennisdl). Matched on both names, a few days either side of the tournament week, same
winner - as tennischall.py does.

For each tour, grade and year: matches in the files · found on Betfair · with a price on BOTH players 2 hours before and at the start
(the pair adding up to about 100%, so one stale trade doesn't count) · how busy the market was before the start (price changes).
Men's Challengers go through the same count as a yardstick, if tennischall has fetched them.
How far the 2-hour price sits from the price at the start is shown for years before 2026 only - 2026 stays unseen, counts apart."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from .tennis import HF, HF_DATASET, TS_COLS, _hf_files, connect, sk_keys, stats_rows
from .tennissp import _pair, best_file

FIRST, BEFORE, AFTER, LOCKED = 2016, 4, 10, 2026
FILES = ((r"atp_matches_futures_(\d{4})\.csv$", "ATP"), (r"wta_matches_qual_itf_(\d{4})\.csv$", "WTA"))
WHO = {"ATP": "MEN'S ITF", "WTA": "WOMEN'S ITF (the files also hold main-tour qualifying)", "CH": "MEN'S CHALLENGERS, the yardstick"}
BUSY = 50       # price changes before the start: a market somebody was really trading


def fetch(db, get=None) -> str:
    """The ITF files into tit. get = {path: function returning the file's text} (tests); None = the archive itself."""
    db.execute("CREATE TABLE IF NOT EXISTS tit AS SELECT * FROM ts WHERE 0")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS tit_one ON tit (tour, tdate, tourney, winner, loser, round)")
    db.execute("CREATE INDEX IF NOT EXISTS tit_day ON tit (tdate)")
    db.execute("CREATE TABLE IF NOT EXISTS tit_files (path TEXT PRIMARY KEY)")
    if get is None:
        import requests
        s = requests.Session()
        s.headers["User-Agent"] = "bbbot-research/1.0"

        def one(p):
            r = s.get(f"{HF}/datasets/{HF_DATASET}/resolve/main/{p}", timeout=120)
            r.raise_for_status()
            return r.text
        get = {p: (lambda p=p: one(p)) for p in _hf_files(s)}
    done = {p for p, in db.execute("SELECT path FROM tit_files")}
    this_year, n, files = str(date.today().year), 0, 0
    for p in sorted(get):
        tour = next((t for pat, t in FILES if (m := re.search(pat, p)) and int(m.group(1)) >= FIRST), None)
        if not tour or (p in done and this_year not in p):          # this year's file keeps growing: read it again each time
            continue
        rows = stats_rows(get[p](), tour)
        db.executemany(f"INSERT OR REPLACE INTO tit ({TS_COLS}) VALUES (" + ",".join("?" * 35) + ")", rows)
        db.execute("INSERT OR IGNORE INTO tit_files VALUES (?)", (p,))
        db.commit()
        n, files = n + len(rows), files + 1
        print(f"  {p.rsplit('/', 1)[-1]}: {len(rows)} matches", flush=True)
    return f"fetched {n} ITF matches from {files} files" if files else ""


def grade(tour: str, level, tourney) -> str:
    """'M15' / 'W75' where the files say so; otherwise the file's own level code, as it is."""
    lv, sex = str(level or "").strip().upper(), "M" if tour == "ATP" else "W"
    if lv.isdigit():
        return f"{sex}{int(lv)}"
    m = re.match(rf"\s*{sex}(\d{{2,3}})\b", str(tourney or "").upper())
    return f"{sex}{m.group(1)}" if m else f"level '{lv or '?'}'"


def _is_qual(rnd) -> bool:
    r = str(rnd or "").upper()
    return r.startswith("Q") and r != "QF"


def count(db, table: str, tour: str, year: int, only_level: str | None = None) -> dict:
    """{grade: figures} for one tour and year. A year at a time, so the Betfair table is never all in memory."""
    q = f"SELECT tdate, tourney, level, round, winner, loser, w_svpt FROM {table} WHERE tour=? AND tdate >= ? AND tdate < ?"
    rows = sorted(db.execute(q, (tour, f"{year}-01-01", f"{year + 1}-01-01")), key=lambda r: (r[0], str(r[1]), str(r[3]), r[4], r[5]))
    if only_level:
        rows = [r for r in rows if str(r[2] or "").strip().upper() == only_level]
    if not rows:
        return {}
    keys = {nm: sk_keys(nm) for r in rows for nm in (r[4], r[5])}
    players = set().union(*keys.values())
    met = {(a, b) for r in rows for a in keys[r[4]] for b in keys[r[5]]}
    lo, hi = (date(year, 1, 1) - timedelta(days=BEFORE)).isoformat(), (date(year + 1, 1, 1) + timedelta(days=AFTER)).isoformat()
    idx = defaultdict(list)
    for mid, day, p1, p2, win, e1, e2, a1, a2, tk in db.execute(
            "SELECT market_id, day, p1, p2, winner, e1, e2, pre1, pre2, ticks FROM tbf WHERE winner IN (0, 1) AND day >= ? AND day <= ?", (lo, hi)):
        w, lz = (sk_keys(x) & players for x in ((p1, p2) if win == 0 else (p2, p1)))
        if not w or not lz:
            continue
        px = (e1, e2, a1, a2) if win == 0 else (e2, e1, a2, a1)
        for a in w:
            for b in lz:
                if (a, b) in met:
                    idx[(a, b)].append((day, mid, *px, tk or 0))
    out, used = {}, set()
    for tdate, tourney, level, rnd, w, lz, svpt in rows:
        g = out.setdefault(grade(tour, level, tourney), dict(n=0, bf=0, two=0, off=0, both=0, ticks=[], move=[], stats=0, qual=0, last=""))
        t0 = date.fromisoformat(tdate)
        a, b = (t0 - timedelta(days=BEFORE)).isoformat(), (t0 + timedelta(days=AFTER)).isoformat()
        got = sorted({m for x in keys[w] for y in keys[lz] for m in idx.get((x, y), ()) if a <= m[0] <= b and m[1] not in used})
        g["n"] += 1
        g["stats"] += bool(svpt)
        g["qual"] += _is_qual(rnd)
        g["last"] = max(g["last"], got[0][0] if got else tdate)
        if not got:
            continue
        mk = got[0]
        used.add(mk[1])
        early, pre = _pair(mk[2], mk[3]), _pair(mk[4], mk[5])
        g["bf"] += 1
        g["two"] += early is not None
        g["off"] += pre is not None
        if early is not None and pre is not None:
            g["both"] += 1
            g["ticks"].append(mk[6])
            if year < LOCKED:
                g["move"].append(abs(np.log(early / pre)))
    return out


def _order(g: str):
    m = re.match(r"[MW](\d+)$", g)
    return (0, int(m.group(1)), g) if m else (1, 0, g)


def _line(label: str, rows: list[dict]) -> str:
    n = sum(r["n"] for r in rows)
    bf, both = sum(r["bf"] for r in rows), sum(r["both"] for r in rows)
    ticks = [t for r in rows for t in r["ticks"]]
    s = f"  {label}: {n} matches · on Betfair {bf} ({bf / n:.0%}) · priced at both times {both} ({both / n:.0%})"
    if ticks:
        s += f" · price changes: middle {np.median(ticks):.0f}, busy ({BUSY}+) {sum(t >= BUSY for t in ticks)}"
    return s


def report(db, years: range) -> str:
    tables = [("tit", "ATP", None), ("tit", "WTA", None)]
    if db.execute("SELECT name FROM sqlite_master WHERE name='tch'").fetchone():
        tables.append(("tch", "CH", "C"))
    out = ["ITF TENNIS: HOW MUCH IS THERE TO TEST ON? A look only - nothing judged, no bets counted.",
           f"  'priced at both times' = a price on both players 2 hours before AND at the start · 'busy' = {BUSY}+ price changes before the start",
           f"  the 2-hour price's distance from the start price is from years before {LOCKED} only"]
    for table, key, lvl in tables:
        tour = "ATP" if key == "CH" else key
        by = defaultdict(dict)                                  # grade -> year -> figures
        for y in years:
            for g, f in count(db, table, tour, y, lvl).items():
                by[g if key != "CH" else "Challenger"][y] = f
        out.append(f"\n{WHO[key]}")
        if not by:
            out.append("  nothing in the files")
            continue
        last = max(f["last"] for ys in by.values() for f in ys.values())
        out.append(f"  results run to {last}")
        small = []
        for g in sorted(by, key=_order):
            rows = list(by[g].values())
            n = sum(r["n"] for r in rows)
            if n < 500 and key != "CH":
                small.append(f"{g} {n}")
                continue
            move = [m for r in rows for m in r["move"]]
            out.append(_line(g.upper() if key == "CH" else g, rows) + (f" · 2-hour price typically {np.exp(np.median(move)) - 1:.1%} from the start price" if move else ""))
            out.append(f"     with serve stats {sum(r['stats'] for r in rows) / n:.0%} · qualifying rounds {sum(r['qual'] for r in rows) / n:.0%}")
            out.append("     by year, priced at both times / busy: " + " · ".join(
                f"{y} {by[g][y]['both']}/{sum(t >= BUSY for t in by[g][y]['ticks'])}" for y in sorted(by[g])))
        if small:
            out.append("  too small to show (under 500 matches): " + ", ".join(small))
    out.append("\nNEXT: Harry picks the grade and the angle; the pass bar is written down before anything is run.")
    return "\n".join(out)


def run(base, get=None, years: range | None = None) -> str:
    path = best_file(base)
    db = connect(path)
    said = fetch(db, get)
    if said:
        print("  " + said, flush=True)
    if not db.execute("SELECT 1 FROM tit LIMIT 1").fetchone():
        return "No ITF results came down - nothing to count."
    print("  matching results to Betfair, a year at a time", flush=True)
    return report(db, years or range(FIRST, date.today().year + 1))
