"""Do unders beat the market? football-data.co.uk CSVs (free): every match in ~20 European leagues,
O/U 2.5 closing odds (Pinnacle, max, average, Bet365, Betfair exchange where present) + result.
ROI backing every Under 2.5 (and Over 2.5 for comparison) by price source, league, season and price band."""
from __future__ import annotations

import csv
import io
import logging
import time
from collections import defaultdict

log = logging.getLogger(__name__)
LEAGUES = {"E0": "Premier League", "E1": "Championship", "E2": "League One", "E3": "League Two",
           "EC": "National League", "SC0": "Scot Prem", "SC1": "Scot Champ", "D1": "Bundesliga",
           "D2": "Bundesliga 2", "I1": "Serie A", "I2": "Serie B", "SP1": "La Liga", "SP2": "Segunda",
           "F1": "Ligue 1", "F2": "Ligue 2", "N1": "Eredivisie", "B1": "Belgium", "P1": "Portugal",
           "T1": "Turkey", "G1": "Greece"}
# (label, under column, over column) - closing prices first, pre-match as fallback
SOURCES = [("Pinnacle close", "PC<2.5", "PC>2.5"), ("Best price close", "MaxC<2.5", "MaxC>2.5"),
           ("Bet365 close", "B365C<2.5", "B365C>2.5"), ("Betfair exch close", "BFEC<2.5", "BFEC>2.5"),
           ("Average close", "AvgC<2.5", "AvgC>2.5")]


def seasons(first: int = 2015, last: int = 2025):
    return [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(first, last + 1)]


def fetch(session, season: str, code: str) -> list[dict]:
    url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
    r = session.get(url, timeout=30)
    if r.status_code != 200:
        return []
    text = r.content.decode("latin-1")
    return list(csv.DictReader(io.StringIO(text)))


def _f(x):
    try:
        v = float(x)
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def load(first=2015, last=2025) -> list[dict]:
    import requests
    s = requests.Session()
    rows = []
    for season in seasons(first, last):
        for code, name in LEAGUES.items():
            try:
                for m in fetch(s, season, code):
                    try:
                        goals = int(m["FTHG"]) + int(m["FTAG"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    rows.append({"season": season, "league": name, "goals": goals,
                                 **{lab: (_f(m.get(u)), _f(m.get(o))) for lab, u, o in SOURCES}})
            except Exception as e:  # noqa: BLE001
                log.warning("%s %s: %s", season, code, e)
            time.sleep(0.2)
    return rows


def _roi(rows, lab, side, commission=0.0):
    pl, n = 0.0, 0
    for r in rows:
        u, o = r[lab]
        price = u if side == "under" else o
        if not price:
            continue
        won = r["goals"] <= 2 if side == "under" else r["goals"] >= 3
        pl += (price - 1) * (1 - commission) if won else -1
        n += 1
    return (pl / n if n else 0.0), n


def report(rows) -> str:
    if not rows:
        return "No matches downloaded."
    out = [f"UNDERS vs OVERS · {len(rows)} matches · {rows[0]['season']}-{rows[-1]['season']} · "
           "ROI backing every one at that price (Betfair after 2% commission)", ""]
    for lab, *_ in SOURCES:
        comm = 0.02 if "Betfair" in lab else 0.0
        ru, nu = _roi(rows, lab, "under", comm)
        ro, no = _roi(rows, lab, "over", comm)
        if nu:
            out.append(f"{lab:19} Under {ru:+.1%} (n{nu}) · Over {ro:+.1%} (n{no})")
    out.append("\nUNDER 2.5 at best price, by season:")
    by = defaultdict(list)
    for r in rows:
        by[r["season"]].append(r)
    for sea, rs in sorted(by.items()):
        ru, nu = _roi(rs, "Best price close", "under")
        rp, _ = _roi(rs, "Pinnacle close", "under")
        out.append(f"  20{sea[:2]}/{sea[2:]}: best {ru:+.1%} · Pinnacle {rp:+.1%} (n{nu})")
    out.append("\nUNDER 2.5 at best price, by league (all seasons):")
    by = defaultdict(list)
    for r in rows:
        by[r["league"]].append(r)
    res = sorted(((_roi(rs, "Best price close", "under"), lg) for lg, rs in by.items()), key=lambda x: -x[0][0])
    for (roi, n), lg in res:
        out.append(f"  {lg:15} {roi:+.1%} (n{n})")
    out.append("\nUNDER 2.5 at best price, by Pinnacle closing price of the under:")
    bands = [(1.0, 1.7, "<1.70 (under favoured)"), (1.7, 2.0, "1.70-2.00"), (2.0, 2.4, "2.00-2.40"),
             (2.4, 99, "2.40+ (under the outsider)")]
    for lo, hi, lab in bands:
        rs = [r for r in rows if r["Pinnacle close"][0] and lo <= r["Pinnacle close"][0] < hi]
        roi, n = _roi(rs, "Best price close", "under")
        out.append(f"  {lab:27} {roi:+.1%} (n{n})")
    return "\n".join(out)
