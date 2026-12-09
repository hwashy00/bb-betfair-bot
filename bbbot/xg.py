"""Understat xG (free; Premier League, La Liga, Bundesliga, Serie A, Ligue 1; 2014/15 on) into football.sqlite.

us_team: one row per team per match - xG, xGA, npxG, npxGA, pressing (PPDA for/against), deep completions.
xg:      joined onto football-data matches (div, date, home, away): xgh, xga, npxgh, npxga, ppdah, ppdaa,
         deeph, deepa. Names differ between the sites ("Man United" vs "Manchester United"), so matches are paired
         by date (±1 day) + name similarity, and the team-name map is learned and reused.

Understat embeds JSON in the league page (`var teamsData = JSON.parse('...')`); newer versions serve it from
/getLeagueData/<league>/<year>. Both are tried. If the site is down/maintenance, the command says so."""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
from difflib import SequenceMatcher

log = logging.getLogger(__name__)
US = {"EPL": "E0", "La_liga": "SP1", "Bundesliga": "D1", "Serie_A": "I1", "Ligue_1": "F1"}
STRIP = {"fc", "afc", "cf", "sc", "ac", "as", "ss", "ssc", "us", "sv", "vfb", "vfl", "tsg", "fsv", "rc", "rcd",
         "ud", "cd", "sd", "ca", "real", "club", "de", "the", "and", "1"}
ALIAS = {"manchester": "man", "wolverhampton": "wolves", "nottingham": "nottm", "west bromwich": "west brom",
         "queens park rangers": "qpr", "borussia monchengladbach": "mgladbach", "borussia m gladbach": "mgladbach",
         "bayer leverkusen": "leverkusen", "eintracht frankfurt": "ein frankfurt", "paris saint germain": "paris sg",
         "athletic bilbao": "ath bilbao", "atletico madrid": "ath madrid", "internazionale": "inter",
         "parma calcio": "parma", "deportivo la coruna": "la coruna", "saint etienne": "st etienne"}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    for k, v in ALIAS.items():
        s = s.replace(k, v)
    return " ".join(w for w in s.split() if w not in STRIP)


def sim(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / len(ta | tb)
    return max(SequenceMatcher(None, a, b).ratio(), jac)


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS us_team (league TEXT, season TEXT, date TEXT, team TEXT, opp TEXT,
                  h_a TEXT, xg REAL, xga REAL, npxg REAL, npxga REAL, ppda REAL, ppda_allowed REAL, deep REAL,
                  deep_allowed REAL, scored INTEGER, missed INTEGER, PRIMARY KEY (league, date, team))""")
    db.execute("""CREATE TABLE IF NOT EXISTS xg (div TEXT, date TEXT, home TEXT, away TEXT, xgh REAL, xga REAL,
                  npxgh REAL, npxga REAL, ppdah REAL, ppdaa REAL, deeph REAL, deepa REAL,
                  PRIMARY KEY (div, date, home, away))""")
    db.commit()


def parse_page(html: str) -> dict:
    """{'teams': {...}, 'dates': [...]} from a league page (embedded JSON.parse strings)."""
    out = {}
    for var, key in (("teamsData", "teams"), ("datesData", "dates")):
        m = re.search(var + r"\s*=\s*JSON\.parse\('(.*?)'\)", html, re.S)
        if m:
            out[key] = json.loads(m.group(1).encode().decode("unicode_escape"))
    return out


def fetch(session, league: str, year: int) -> tuple[dict, str]:
    """Returns (data, note). data has 'teams' (+ maybe 'dates')."""
    hdr = {"User-Agent": "Mozilla/5.0 (bbbot research)", "X-Requested-With": "XMLHttpRequest"}
    note = ""
    try:
        r = session.get(f"https://understat.com/getLeagueData/{league}/{year}", headers=hdr, timeout=30)
        if r.status_code == 200 and r.text.strip().startswith("{"):
            d = r.json()
            if d.get("teams"):
                return d, "api"
        note = f"api {r.status_code}"
    except Exception as e:  # noqa: BLE001
        note = f"api {str(e)[:60]}"
    try:
        r = session.get(f"https://understat.com/league/{league}/{year}", headers={"User-Agent": hdr["User-Agent"]},
                        timeout=30)
        if "come back soon" in r.text.lower():
            return {}, "Understat is showing a maintenance page"
        d = parse_page(r.text)
        if d.get("teams"):
            return d, "page"
        note += f" · page {r.status_code} without data"
    except Exception as e:  # noqa: BLE001
        note += f" · page {str(e)[:60]}"
    return {}, note


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def team_rows(league: str, season: str, teams: dict) -> list[tuple]:
    """Flatten teamsData -> us_team rows. Opponent is filled later from the other team's same-date row."""
    rows = []
    for t in teams.values():
        name = t.get("title")
        for h in t.get("history") or []:
            pp, pa = h.get("ppda") or {}, h.get("ppda_allowed") or {}
            ppda = _f(pp.get("att")) / _f(pp.get("def")) if _f(pp.get("att")) and _f(pp.get("def")) else None
            ppda_al = _f(pa.get("att")) / _f(pa.get("def")) if _f(pa.get("att")) and _f(pa.get("def")) else None
            rows.append((league, season, (h.get("date") or "")[:10], name, None, h.get("h_a"), _f(h.get("xG")),
                         _f(h.get("xGA")), _f(h.get("npxG")), _f(h.get("npxGA")), ppda, ppda_al,
                         _f(h.get("deep")), _f(h.get("deep_allowed")), h.get("scored"), h.get("missed")))
    return rows


def download(path: str, first: int = 2014) -> str:
    import requests

    from .football import connect
    db = connect(path)
    _ensure(db)
    s = requests.Session()
    t = date.today()
    last = t.year if t.month >= 8 else t.year - 1
    lines, n = [], 0
    for league in US:
        got = []
        for year in range(first, last + 1):
            season = f"{year % 100:02d}{(year + 1) % 100:02d}"
            have = db.execute("SELECT COUNT(*) FROM us_team WHERE league=? AND season=?", (league, season)).fetchone()[0]
            if have and year < last - 1:
                got.append(f"{season}✓")
                continue
            data, note = fetch(s, league, year)
            if not data:
                lines.append(f"{league} {season}: no data ({note})")
                if "maintenance" in note:
                    return "\n".join(lines + ["Understat is down for maintenance - try again later."])
                continue
            rows = team_rows(league, season, data["teams"])
            db.executemany("INSERT OR REPLACE INTO us_team VALUES (" + ",".join("?" * 16) + ")", rows)
            db.commit()
            n += len(rows)
            got.append(f"{season}:{len(rows) // 2}")
            time.sleep(1.0)
        lines.append(f"{league}: " + " ".join(got))
    lines.append(f"\nstored {n} team-match rows")
    lines.append(link(db))
    return "\n".join(lines)


def link(db) -> str:
    """Pair Understat team-matches with football-data matches -> xg table. Returns a coverage summary."""
    _ensure(db)
    out = []
    for league, div in US.items():
        us = defaultdict(dict)  # date -> team -> row
        for r in db.execute("SELECT date, team, h_a, xg, xga, npxg, npxga, ppda, deep FROM us_team WHERE league=?",
                            (league,)):
            us[r[0]][r[1]] = r
        fb = db.execute("SELECT date, home, away FROM fb WHERE div=?", (div,)).fetchall()
        votes = defaultdict(Counter)
        pairs = []
        for d, home, away in fb:
            cands = []
            for dd in (d, (date.fromisoformat(d) - timedelta(days=1)).isoformat(),
                       (date.fromisoformat(d) + timedelta(days=1)).isoformat()):
                for team, r in us.get(dd, {}).items():
                    cands.append((dd, team, r))
            hs = [c for c in cands if c[2][2] == "h"]
            as_ = [c for c in cands if c[2][2] == "a"]
            if not hs or not as_:
                continue
            bh = max(hs, key=lambda c: sim(home, c[1]))
            ba = max((c for c in as_ if c[0] == bh[0]), key=lambda c: sim(away, c[1]), default=None)
            if ba is None:
                continue
            score = sim(home, bh[1]) + sim(away, ba[1])
            pairs.append((score, d, home, away, bh, ba))
            if score >= 1.4:
                votes[home][bh[1]] += 1
                votes[away][ba[1]] += 1
        # learned map: football-data name -> Understat name (most common confident pairing)
        nmap = {k: c.most_common(1)[0][0] for k, c in votes.items()}
        rows = []
        for score, d, home, away, bh, ba in pairs:
            if nmap.get(home) == bh[1] and nmap.get(away) == ba[1] or score >= 1.6:
                h, a = bh[2], ba[2]
                rows.append((div, d, home, away, h[3], a[3], h[5], a[5], h[7], a[7], h[8], a[8]))
        db.executemany("INSERT OR REPLACE INTO xg VALUES (" + ",".join("?" * 12) + ")", rows)
        db.commit()
        tot = db.execute("SELECT COUNT(*) FROM fb WHERE div=? AND season>='1415'", (div,)).fetchone()[0]
        out.append(f"{league:10} linked {len(rows)} of {tot} matches since 2014/15"
                   + (f" · unmatched names: {', '.join(sorted(set(n for _, _, h, a, _, _ in pairs for n in (h, a)) - set(nmap)))[:120]}"
                      if len(rows) < 0.9 * tot else ""))
    return "\n".join(out)
