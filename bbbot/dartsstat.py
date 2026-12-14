"""Statorium darts API (paid, PDC Basic) - step 0: probe what the key gives us. Read-only, nothing stored.

Key: STATORIUM_KEY in /opt/bbbot/.env (hidden input; never printed - masked in every message).
API (docs: statorium.com/darts-api-documentation): https://darts.statorium.com/api/v1/
  leagues/?apikey=            all leagues
  leagues/{id}/?apikey=       one league + its seasons (seasonID, seasonName)
  matches/?season_id=&apikey= matches of a season
  matches/{id}/?apikey=       one match (score.sets[].legs[].throws[] = visits; statistic[] = 180s, checkouts...)
The probe is defensive: field names are taken from the docs, but it prints what it actually sees."""
from __future__ import annotations

import os
import time

BASE = "https://darts.statorium.com/api/v1/"
PAUSE = 1.0
WANT = ("players championship", "european tour", "darts open", "darts trophy", "grand prix", "world championship",
        "premier league", "modus", "uk open", "matchplay", "grand slam", "masters")


def key() -> str:
    return os.environ.get("STATORIUM_KEY", "").strip()


def _mask(text: str) -> str:
    k = key()
    return text.replace(k, "***") if k else text


def get(path: str, getter=None, **params):
    """GET BASE+path with the key; returns parsed JSON. Errors are masked (the key is never shown)."""
    if getter is None:
        import requests

        def getter(url, params):
            r = requests.get(url, params=params, timeout=40, headers={"User-Agent": "bbbot-darts"})
            r.raise_for_status()
            return r.json()
    try:
        return getter(BASE + path, dict(params, apikey=key()))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(_mask(str(e))[:200]) from None


def _dicts(obj, need: str) -> list[dict]:
    """Every dict (anywhere in obj) that has the key `need` - copes with whatever wrapping the API uses."""
    out = []
    if isinstance(obj, dict):
        if need in obj:
            out.append(obj)
        for v in obj.values():
            out += _dicts(v, need)
    elif isinstance(obj, list):
        for v in obj:
            out += _dicts(v, need)
    return out


def _name(d: dict, *keys) -> str:
    for k in keys + ("name", "title", "fullName", "shortName"):
        if d.get(k):
            return str(d[k])
    return ""


def _id(d: dict, *keys):
    for k in keys + ("id", "ID"):
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _items(obj, idkey: str) -> list[dict]:
    """Dicts that carry an id (documented key or plain 'id') AND a name - skips nested bits like {'id': country}."""
    found = _dicts(obj, idkey)
    if found:
        return found
    return [d for d in _dicts(obj, "id") if _name(d)]


def match_summary(m: dict) -> list[str]:
    """What one match record holds: players, score, stats fields, legs/visits."""
    h, a = m.get("homeParticipant") or {}, m.get("awayParticipant") or {}
    out = [f"    {m.get('matchDate', '?')} {_name(h, 'participantName')} {h.get('score', '?')}-"
           f"{a.get('score', '?')} {_name(a, 'participantName')}  (match id {_id(m, 'matchID')})"]
    stats = m.get("statistic") or []
    if stats:
        out.append("      stats: " + ", ".join(f"{s.get('fieldName')} {s.get('homeValue')}/{s.get('awayValue')}"
                                               for s in stats[:12]))
    else:
        out.append("      stats: none in this record")
    sets = ((m.get("score") or {}).get("sets")) or []
    legs = [lg for st in sets for lg in (st.get("legs") or [])]
    visits = [t for lg in legs for t in (lg.get("throws") or [])]
    out.append(f"      legs {len(legs)} · visits {len(visits)}"
               + (f" · first leg starts with {'home' if (legs[0].get('throws') or [{}])[0].get('isHome') in (1, '1') else 'away'}"
                  if legs and legs[0].get("throws") else ""))
    return out


def probe(getter=None, sleep=time.sleep) -> str:
    if not key():
        return "No STATORIUM_KEY in /opt/bbbot/.env yet - add it with the hidden-input command, then restart."
    out = ["STATORIUM DARTS API PROBE (key masked)"]
    try:
        raw = get("leagues/", getter)
    except RuntimeError as e:
        return "\n".join(out + [f"leagues: ERROR {e}"])
    import json
    leagues = _items(raw, "leagueID")
    out.append(f"leagues available: {len(leagues)}")
    out.append("raw answer sample (key masked): " + _mask(json.dumps(raw)[:700]))
    if not leagues:
        return "\n".join(out)
    wanted = [lg for lg in leagues if any(w in _name(lg, "leagueName", "name").lower() for w in WANT)]
    for lg in wanted[:40]:
        out.append(f"  {str(_id(lg, 'leagueID')):>5}  {_name(lg, 'leagueName')}")
    others = [_name(lg, "leagueName", "name") for lg in leagues if lg not in wanted]
    if others:
        out.append("  other leagues: " + ", ".join(others[:30]) + (" ..." if len(others) > 30 else ""))

    # seasons of the most useful leagues: Players Championship first
    order = sorted(wanted, key=lambda lg: (0 if "players championship" in _name(lg, "leagueName", "name").lower()
                                           else 1 if "european" in _name(lg, "leagueName", "name").lower() else 2))
    sample_season = None
    for lg in order[:6]:
        sleep(PAUSE)
        try:
            sraw = get(f"leagues/{_id(lg, 'leagueID')}/", getter)
            seasons = _items(sraw, "seasonID")
            if not seasons:
                out.append("    league raw sample: " + _mask(json.dumps(sraw)[:500]))
        except RuntimeError as e:
            out.append(f"  {_name(lg, 'leagueName')}: seasons ERROR {e}")
            continue
        names = sorted(_name(s, "seasonName", "name") for s in seasons)
        out.append(f"  {_name(lg, 'leagueName')}: {len(seasons)} seasons"
                   + (f", {names[0]} .. {names[-1]}" if names else ""))
        if sample_season is None and seasons:
            done = [s for s in seasons if _name(s, "seasonName", "name") < "2026-12"]
            pick = sorted(done or seasons, key=lambda s: _name(s, "seasonName", "name"))[-1]
            sample_season = (lg, pick)

    if sample_season:
        lg, s = sample_season
        sleep(PAUSE)
        sid = _id(s, "seasonID")
        out.append(f"\nSAMPLE: {_name(lg, 'leagueName')} season {_name(s, 'seasonName')} (season id {sid})")
        try:
            mraw = get("matches/", getter, season_id=sid)
            ms = _items(mraw, "matchID") or [d for d in _dicts(mraw, "homeParticipant")]
        except RuntimeError as e:
            return "\n".join(out + [f"  matches: ERROR {e}"])
        if not ms:
            out.append("  matches raw sample: " + _mask(json.dumps(mraw)[:700]))
        out.append(f"  matches in the season: {len(ms)}")
        played = [m for m in ms if str((m.get("matchStatus") or {}).get("statusID")) in ("1", "2", "3")] or ms
        for m in played[:2]:
            out += match_summary(m)
            mid = _id(m, "matchID")
            if not m.get("statistic") and mid:
                sleep(PAUSE)
                try:
                    full = _items(get(f"matches/{mid}/", getter), "matchID") or []
                    if full:
                        out.append("    full match record:")
                        out += match_summary(full[0])
                except RuntimeError as e:
                    out.append(f"    match detail ERROR {e}")
    return "\n".join(out)


# ---------------------------------------------------------------- downloader -> darts.sqlite

import json as _json
import logging as _logging
import zlib as _zlib
from datetime import date as _date

_log = _logging.getLogger(__name__)
FIRST_YEAR = 2019
SKIP_LEAGUES = ("women",)
STAT_FIELDS = {"average 3 darts": "avg", "thrown 180": "s180", "thrown over 140": "s140", "thrown over 100": "s100",
               "highest checkout": "hco", "checkouts over 100": "co100", "checkouts accuracy": "coacc"}


def ensure(db) -> None:
    cols = ", ".join(f"{c}_h REAL, {c}_a REAL" for c in STAT_FIELDS.values())
    db.execute(f"""CREATE TABLE IF NOT EXISTS st_match (match_id INTEGER PRIMARY KEY, league_id INTEGER, league TEXT,
                   season_id INTEGER, season TEXT, day TEXT, home TEXT, away TEXT, score_h INTEGER, score_a INTEGER,
                   {cols}, legs INTEGER, visits INTEGER, raw BLOB)""")
    db.execute("""CREATE TABLE IF NOT EXISTS st_leg (match_id INTEGER, set_no INTEGER, leg_no INTEGER,
                  starter INTEGER, winner INTEGER, darts_h INTEGER, darts_a INTEGER, first9_h REAL, first9_a REAL,
                  scored_h REAL, scored_a REAL, PRIMARY KEY (match_id, set_no, leg_no))""")
    db.execute("""CREATE TABLE IF NOT EXISTS st_season (season_id INTEGER PRIMARY KEY, league_id INTEGER,
                  league TEXT, name TEXT, matches INTEGER, listed TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS st_match_day ON st_match (day)")
    db.commit()


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _home(t) -> int:
    return 1 if t.get("isHome") in (1, "1", True, "true") else 0


def parse_match(m: dict) -> tuple[dict, list[tuple]]:
    """Full match record -> (match row dict, leg rows). Leg: starter / winner 1 = home, 0 = away; first9 = points
    from that player's first 3 visits of the leg."""
    h, a = m.get("homeParticipant") or {}, m.get("awayParticipant") or {}
    row = {"match_id": _id(m, "matchID"), "day": str(m.get("matchDate") or "")[:10],
           "home": _name(h, "participantName"), "away": _name(a, "participantName"),
           "score_h": _num(h.get("score")), "score_a": _num(a.get("score"))}
    for s in m.get("statistic") or []:
        key = STAT_FIELDS.get(str(s.get("fieldName", "")).strip().lower())
        if key:
            row[f"{key}_h"], row[f"{key}_a"] = _num(s.get("homeValue")), _num(s.get("awayValue"))
    legs, nvis = [], 0
    for st in ((m.get("score") or {}).get("sets") or []):
        for lg in st.get("legs") or []:
            th = lg.get("throws") or []
            if not th:
                continue
            nvis += len(th)
            side = {1: [t for t in th if _home(t) == 1], 0: [t for t in th if _home(t) == 0]}
            legs.append((row["match_id"], int(_num(st.get("set")) or 1), int(_num(lg.get("leg")) or len(legs) + 1),
                         _home(th[0]), _home(th[-1]),
                         int(sum(_num(t.get("attempts")) or 3 for t in side[1])),
                         int(sum(_num(t.get("attempts")) or 3 for t in side[0])),
                         sum(_num(t.get("score")) or 0 for t in side[1][:3]),
                         sum(_num(t.get("score")) or 0 for t in side[0][:3]),
                         sum(_num(t.get("score")) or 0 for t in side[1]),
                         sum(_num(t.get("score")) or 0 for t in side[0])))
    row["legs"], row["visits"] = len(legs), nvis
    return row, legs


def _year(season_name: str) -> int | None:
    """'2025', '2025 PC 30 Wigan', 'UK Open 2019', '2019/2020' -> the first 4-digit year in the name."""
    import re
    m = re.search(r"(?<!\d)(19|20)\d{2}(?!\d)", season_name or "")
    return int(m.group(0)) if m else None


def _played(m: dict) -> bool:
    h, a = m.get("homeParticipant") or {}, m.get("awayParticipant") or {}
    sh, sa = _num(h.get("score")), _num(a.get("score"))
    day = str(m.get("matchDate") or "")[:10]
    return sh is not None and sa is not None and (sh + sa) > 0 and bool(day) and day < _date.today().isoformat()


def download(db, getter=None, sleep=time.sleep, pause: float = PAUSE, first_year: int = FIRST_YEAR,
             log_every: int = 200, last_year: int | None = None) -> dict:
    """Leagues -> seasons (from first_year) -> match lists -> each played match's full record. Resumable:
    matches already stored are skipped; season match lists are re-read only for seasons of the last 60 days."""
    ensure(db)
    have = {r[0] for r in db.execute("SELECT match_id FROM st_match")}
    stats = {"seasons": 0, "matches": 0, "errors": [], "skipped_known": 0}
    streak = 0

    def call(path, **params):
        nonlocal streak
        for attempt in range(3):
            try:
                res = get(path, getter, **params)
                streak = 0
                return res
            except RuntimeError as e:
                msg = str(e)
                if "429" in msg or "Too Many" in msg:
                    sleep(60 * (attempt + 1))
                    continue
                streak += 1
                stats["errors"].append(f"{path}: {msg[:120]}")
                return None
        streak += 1
        stats["errors"].append(f"{path}: still rate-limited")
        return None

    leagues = _items(call("leagues/") or {}, "leagueID")
    t0 = time.time()
    for lg in leagues:
        lname = _name(lg, "leagueName")
        if any(x in lname.lower() for x in SKIP_LEAGUES):
            continue
        sleep(pause)
        seasons = _items(call(f"leagues/{_id(lg, 'leagueID')}/") or {}, "seasonID")
        for s in seasons:
            sname = _name(s, "seasonName")
            yr = _year(sname)
            if yr is None or yr < first_year or (last_year is not None and yr > last_year):
                continue
            sid = _id(s, "seasonID")
            sleep(pause)
            ms = _items(call("matches/", season_id=sid) or {}, "matchID") or []
            played = [m for m in ms if _played(m)]
            db.execute("INSERT OR REPLACE INTO st_season VALUES (?,?,?,?,?,datetime('now'))",
                       (sid, _id(lg, "leagueID"), lname, sname, len(played)))
            db.commit()
            stats["seasons"] += 1
            for m in played:
                mid = _id(m, "matchID")
                if mid in have or (str(mid).isdigit() and int(mid) in have):
                    stats["skipped_known"] += 1
                    continue
                sleep(pause)
                full = _items(call(f"matches/{mid}/") or {}, "matchID")
                if not full:
                    if streak >= 20:
                        stats["errors"].append("stopped: 20 errors in a row")
                        return stats
                    continue
                row, legs = parse_match(full[0])
                row.update(match_id=int(mid), league_id=_id(lg, "leagueID"), league=lname, season_id=sid,
                           season=sname, raw=_zlib.compress(_json.dumps(full[0]).encode()))
                cols = list(row)
                db.execute(f"INSERT OR REPLACE INTO st_match ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           [row[c] for c in cols])
                db.executemany("INSERT OR REPLACE INTO st_leg VALUES (?,?,?,?,?,?,?,?,?,?,?)", legs)
                db.commit()
                have.add(int(mid))
                stats["matches"] += 1
                if stats["matches"] % log_every == 0:
                    _log.info("statorium: %d matches, %d seasons, %.0f min (%s %s)", stats["matches"],
                              stats["seasons"], (time.time() - t0) / 60, lname, sname)
    return stats


def summary(db) -> str:
    ensure(db)
    out = ["STATORIUM DARTS (darts.sqlite st_match / st_leg)"]
    for lg, n, legs, first, last in db.execute(
            """SELECT league, COUNT(*), SUM(legs), MIN(day), MAX(day) FROM st_match GROUP BY 1 ORDER BY 2 DESC"""):
        out.append(f"  {lg[:34]:34} {n:6} matches · {legs or 0:7} legs · {first} .. {last}")
    yrs = db.execute("""SELECT substr(day,1,4), COUNT(*), SUM(s180_h IS NOT NULL), SUM(coacc_h IS NOT NULL),
                        SUM(legs > 0) FROM st_match GROUP BY 1 ORDER BY 1""").fetchall()
    out.append("  per year: matches (with 180s, with checkout %, with legs): "
               + " ".join(f"{y}:{n}({a},{b},{c})" for y, n, a, b, c in yrs))
    return "\n".join(out)
