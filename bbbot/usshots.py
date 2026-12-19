"""Harry 19 Dec: Understat shot-by-shot + player-by-match data (free) into football.sqlite, for bet builder tests.

us_match:  one row per match - league, season, date, home, away, goals, xG.
us_shot:   every shot - minute, side (h/a), player, result (Goal / SavedShot / MissedShots / BlockedShot / ShotOnPost /
           OwnGoal), xG, situation, shot type, and the SCORE WHEN IT WAS TAKEN (home goals, away goals before the shot)
           so game state (winning / drawing / losing) can be tested.
us_player: one row per player per match - side, position, minutes played, shots, shots on target, goals, xG,
           key passes.

Shots on target = Goal + SavedShot (how bookies settle player SOT: blocked, missed and woodwork don't count; own goals
are not the player's shot).

Match list comes from the league data (getLeagueData/<league>/<year>, 'dates'); each finished match from
getMatchData/<id> (JSON), falling back to the match page's embedded shotsData / rostersData. Resumable: matches already
stored are skipped, so it can be stopped and rerun. ~1.5s between requests to be polite."""
from __future__ import annotations

import json
import re
import time
from datetime import date

ON_TARGET = ("Goal", "SavedShot")
HDR = {"User-Agent": "Mozilla/5.0 (bbbot research)", "X-Requested-With": "XMLHttpRequest"}


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS us_match (match_id TEXT PRIMARY KEY, league TEXT, season TEXT, date TEXT,
                  home TEXT, away TEXT, hg INTEGER, ag INTEGER, hxg REAL, axg REAL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS us_shot (shot_id TEXT PRIMARY KEY, match_id TEXT, minute INTEGER,
                  h_a TEXT, player_id TEXT, player TEXT, result TEXT, xg REAL, situation TEXT, shot_type TEXT,
                  hg_before INTEGER, ag_before INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS us_player (match_id TEXT, player_id TEXT, player TEXT, h_a TEXT,
                  team TEXT, position TEXT, minutes INTEGER, shots INTEGER, sot INTEGER, goals INTEGER, xg REAL,
                  key_passes INTEGER, PRIMARY KEY (match_id, player_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS us_shot_m ON us_shot (match_id)")
    db.execute("CREATE INDEX IF NOT EXISTS us_player_p ON us_player (player_id)")
    db.commit()


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _i(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def _embedded(html: str, var: str):
    m = re.search(var + r"\s*=\s*JSON\.parse\('(.*?)'\)", html, re.S)
    return json.loads(m.group(1).encode().decode("unicode_escape")) if m else None


def fetch_match(session, mid: str) -> tuple[dict, str]:
    """{'shots': {'h': [...], 'a': [...]}, 'rosters': {'h': {...}, 'a': {...}}} for one match."""
    note = ""
    try:
        r = session.get(f"https://understat.com/getMatchData/{mid}", headers=HDR, timeout=30)
        if r.status_code == 200 and r.text.strip().startswith("{"):
            d = r.json()
            if d.get("shots") is not None:
                return d, "api"
        note = f"api {r.status_code}"
    except Exception as e:  # noqa: BLE001
        note = f"api {str(e)[:60]}"
    try:
        r = session.get(f"https://understat.com/match/{mid}", headers={"User-Agent": HDR["User-Agent"]}, timeout=30)
        if "come back soon" in r.text.lower():
            return {}, "maintenance"
        shots, rosters = _embedded(r.text, "shotsData"), _embedded(r.text, "rostersData")
        if shots is not None:
            return {"shots": shots, "rosters": rosters or {}}, "page"
        note += f" · page {r.status_code} without data"
    except Exception as e:  # noqa: BLE001
        note += f" · page {str(e)[:60]}"
    return {}, note


def score_before(shots: list[dict], hg: int | None, ag: int | None) -> dict:
    """shot id -> (home goals, away goals) before that shot. Own goals: Understat's side for them is not certain, so
    both readings are tried and the one that matches the final score is used."""
    order = sorted(shots, key=lambda s: (_i(s.get("minute")) or 0, _i(s.get("id")) or 0))
    best = None
    for og_flip in (False, True):
        h = a = 0
        out = {}
        for s in order:
            out[str(s.get("id"))] = (h, a)
            res, side = s.get("result"), s.get("h_a")
            if res == "Goal" or res == "OwnGoal":
                to_home = (side == "h") != (og_flip and res == "OwnGoal")
                h, a = (h + 1, a) if to_home else (h, a + 1)
        if hg is None or (h, a) == (hg, ag):
            return out
        best = best or out
    return best or {}


def rows_for(mid: str, data: dict, hg, ag) -> tuple[list, list]:
    shots = [dict(s, h_a=s.get("h_a") or side) for side in ("h", "a") for s in (data.get("shots") or {}).get(side) or []]
    before = score_before(shots, hg, ag)
    srows = [(str(s.get("id")), mid, _i(s.get("minute")), s.get("h_a"), str(s.get("player_id")), s.get("player"),
              s.get("result"), _f(s.get("xG")), s.get("situation"), s.get("shotType"),
              *before.get(str(s.get("id")), (None, None))) for s in shots]
    sot: dict = {}
    for s in shots:
        if s.get("result") in ON_TARGET:
            sot[str(s.get("player_id"))] = sot.get(str(s.get("player_id")), 0) + 1
    prows = []
    for side in ("h", "a"):
        for p in ((data.get("rosters") or {}).get(side) or {}).values():
            pid = str(p.get("player_id"))
            prows.append((mid, pid, p.get("player"), side, str(p.get("team_id") or ""), p.get("position"),
                          _i(p.get("time")), _i(p.get("shots")), sot.get(pid, 0), _i(p.get("goals")), _f(p.get("xG")),
                          _i(p.get("key_passes"))))
    return srows, prows


def download(path: str, league: str = "EPL", first: int = 2014, pause: float = 1.5) -> str:
    import requests

    from .football import connect
    from .xg import fetch
    db = connect(path)
    ensure(db)
    s = requests.Session()
    t = date.today()
    last = t.year if t.month >= 8 else t.year - 1
    have = {r[0] for r in db.execute("SELECT match_id FROM us_match")}
    lines, n_new, t0 = [], 0, time.time()
    for year in range(first, last + 1):
        season = f"{year % 100:02d}{(year + 1) % 100:02d}"
        data, note = fetch(s, league, year)
        time.sleep(pause)
        dates = data.get("dates") or []
        if not dates:
            lines.append(f"{season}: no match list ({note})")
            if "maintenance" in note:
                break
            continue
        done = [m for m in dates if m.get("isResult")]
        todo = [m for m in done if str(m.get("id")) not in have]
        got = fails = 0
        for m in todo:
            mid = str(m.get("id"))
            md, why = fetch_match(s, mid)
            time.sleep(pause)
            if not md:
                fails += 1
                if why == "maintenance":
                    lines.append("Understat is down for maintenance - rerun later, it carries on where it stopped")
                    return "\n".join(lines)
                continue
            hg, ag = _i((m.get("goals") or {}).get("h")), _i((m.get("goals") or {}).get("a"))
            srows, prows = rows_for(mid, md, hg, ag)
            db.execute("INSERT OR REPLACE INTO us_match VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (mid, league, season, str(m.get("datetime") or "")[:10], (m.get("h") or {}).get("title"),
                        (m.get("a") or {}).get("title"), hg, ag, _f((m.get("xG") or {}).get("h")),
                        _f((m.get("xG") or {}).get("a"))))
            db.executemany("INSERT OR REPLACE INTO us_shot VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", srows)
            db.executemany("INSERT OR REPLACE INTO us_player VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", prows)
            db.commit()  # every match, so stopping loses nothing and other readers are never blocked for long
            got += 1
            n_new += 1
            if n_new % 100 == 0:
                print(f"  ... {n_new} matches stored ({time.time() - t0:.0f}s)", flush=True)
        lines.append(f"{season}: {len(done)} played · {len(done) - len(todo)} already stored · {got} new"
                     + (f" · {fails} failed (rerun to retry)" if fails else ""))
    lines.append(coverage(db, league))
    return "\n".join(lines)


def coverage(db, league: str = "EPL") -> str:
    ensure(db)
    out = [f"\nSTORED - {league}: matches · shots · player-matches · shots on target"]
    for season, nm, ns, np_, sot in db.execute(
            """SELECT m.season, COUNT(DISTINCT m.match_id),
                      (SELECT COUNT(*) FROM us_shot s JOIN us_match m2 USING(match_id) WHERE m2.season=m.season
                       AND m2.league=m.league),
                      (SELECT COUNT(*) FROM us_player p JOIN us_match m3 USING(match_id) WHERE m3.season=m.season
                       AND m3.league=m.league),
                      (SELECT SUM(sot) FROM us_player p JOIN us_match m4 USING(match_id) WHERE m4.season=m.season
                       AND m4.league=m.league)
               FROM us_match m WHERE m.league=? GROUP BY m.season ORDER BY m.season""", (league,)):
        out.append(f"  {season}: {nm} matches · {ns} shots · {np_} player rows · {sot or 0} on target")
    # sanity check: shots on target per match should be ~8-9 in the Premier League
    r = db.execute("""SELECT COUNT(DISTINCT match_id), SUM(sot), SUM(shots) FROM us_player p JOIN us_match m
                      USING(match_id) WHERE m.league=?""", (league,)).fetchone()
    if r and r[0]:
        out.append(f"  check: {r[2] / r[0]:.1f} shots and {r[1] / r[0]:.1f} on target per match "
                   "(Premier League is normally ~25 shots, ~8-9 on target)")
    return "\n".join(out)


def probe() -> str:
    """Harry 19 Dec: which free sources of player shots data answer from this server right now."""
    import requests
    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0 Safari/537.36", "Accept": "application/json, text/html"}
    tests = [("Understat (league data)", "https://understat.com/getLeagueData/EPL/2026", {"X-Requested-With": "XMLHttpRequest"}),
             ("Understat (home page)", "https://understat.com/", {}),
             ("FotMob (Premier League)", "https://www.fotmob.com/api/leagues?id=47", {}),
             ("Sofascore (Premier League)", "https://api.sofascore.com/api/v1/unique-tournament/17/seasons", {}),
             ("FBref (Premier League)", "https://fbref.com/en/comps/9/Premier-League-Stats", {})]
    out = ["SHOTS DATA SOURCES from this server (OK = gives data; BLOCKED/ERROR = no):"]
    for name, url, extra in tests:
        try:
            r = requests.get(url, headers={**ua, **extra}, timeout=20)
            body = r.text[:3000].lower()
            if r.status_code == 200 and r.text.lstrip().startswith(("{", "[")):
                verdict = "OK - JSON data"
            elif r.status_code == 200 and "errors.css" in body:
                verdict = "ERROR PAGE (site down or blocking this server)"
            elif r.status_code in (403, 429) or "cloudflare" in body or "just a moment" in body:
                verdict = "BLOCKED (bot protection)"
            elif r.status_code == 200:
                verdict = "OK - page"
            else:
                verdict = f"ERROR {r.status_code}"
            out.append(f"  {name:<28} {r.status_code} · {verdict}")
        except Exception as e:  # noqa: BLE001
            out.append(f"  {name:<28} no answer ({str(e)[:60]})")
    return "\n".join(out)
