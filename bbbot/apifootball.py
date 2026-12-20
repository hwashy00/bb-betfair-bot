"""API-Football (api-sports.io) - player match stats (shots, shots on target, fouls, cards, minutes) for player props.

Key: APIFOOTBALL_KEY in /opt/bbbot/.env (from the api-football.com dashboard, header x-apisports-key).
probe(): ~10 requests - plan + usage, which Premier League seasons API-Football says have player stats, and one real
match from a few seasons to see the shots / shots on target are really there."""
from __future__ import annotations

import os
import time

import requests

BASE = "https://v3.football.api-sports.io"
PL = 39


class ApiFootball:
    def __init__(self, key: str | None = None):
        self.key = (key or os.getenv("APIFOOTBALL_KEY", "")).strip()
        if not self.key:
            raise RuntimeError("APIFOOTBALL_KEY missing from /opt/bbbot/.env")
        self.s = requests.Session()
        self.s.headers["x-apisports-key"] = self.key
        self.used = 0
        self.pause = 6.5  # free plan: 10 requests a minute (download() lowers it on a paid plan)

    def get(self, path: str, **params) -> dict:
        r = self.s.get(f"{BASE}/{path}", params=params, timeout=30)
        self.used += 1
        r.raise_for_status()
        j = r.json()
        time.sleep(self.pause)
        return j


def _errors(j) -> str:
    e = j.get("errors")
    if not e:
        return ""
    return "; ".join(f"{k}: {v}" for k, v in e.items()) if isinstance(e, dict) else str(e)


class _Out(list):
    """A list of lines that also prints each line as it is added (live progress)."""
    def __init__(self, live):
        super().__init__()
        self.live = live

    def append(self, x):
        super().append(x)
        if self.live:
            print(x, flush=True)


def probe(api: ApiFootball, seasons=(2016, 2019, 2022, 2024, 2025), live: bool = False) -> str:
    out = _Out(live)
    out.append("API-FOOTBALL CHECK (player shots for player props) - about 7 seconds between requests")
    st = api.get("status")
    resp = st.get("response") or {}
    if isinstance(resp, dict) and resp:
        sub = resp.get("subscription") or {}
        req = resp.get("requests") or {}
        out.append(f"plan: {sub.get('plan')} · active {sub.get('active')} · ends {sub.get('end')} · "
                   f"requests today {req.get('current')}/{req.get('limit_day')}")
    elif _errors(st):
        out.append(f"status: {_errors(st)}")
        return "\n".join(out)
    lg = api.get("leagues", id=PL)
    rows = (lg.get("response") or [{}])[0].get("seasons") or [] if lg.get("response") else []
    if _errors(lg):
        out.append(f"leagues: {_errors(lg)}")
    out.append("Premier League seasons API-Football lists (fixture stats / PLAYER stats):")
    cov = []
    for s in rows:
        c = (s.get("coverage") or {}).get("fixtures") or {}
        cov.append(f"{s.get('year')}: {'Y' if c.get('statistics_fixtures') else '-'}/"
                   f"{'Y' if c.get('statistics_players') else '-'}")
    for i in range(0, len(cov), 6):
        out.append("   " + " · ".join(cov[i:i + 6]))
    out.append("One real match per season (first finished match found):")
    for y in seasons:
        if live:
            print(f"   ...checking {y}", flush=True)
        fx = api.get("fixtures", league=PL, season=y)
        err = _errors(fx)
        if err:
            out.append(f"   {y}: {err}")
            continue
        done = [f for f in fx.get("response") or [] if (f.get("fixture") or {}).get("status", {}).get("short") == "FT"]
        if not done:
            out.append(f"   {y}: no finished matches returned")
            continue
        f = done[len(done) // 2]
        fid = f["fixture"]["id"]
        name = f"{f['teams']['home']['name']} v {f['teams']['away']['name']} {f['fixture']['date'][:10]}"
        pl = api.get("fixtures/players", fixture=fid)
        err = _errors(pl)
        if err:
            out.append(f"   {y}: {name}: {err}")
            continue
        players, with_shots, sot_total = 0, 0, 0
        best = []
        for team in pl.get("response") or []:
            for p in team.get("players") or []:
                st_ = (p.get("statistics") or [{}])[0]
                mins = (st_.get("games") or {}).get("minutes")
                if not mins:
                    continue
                players += 1
                sh = st_.get("shots") or {}
                tot, on = sh.get("total"), sh.get("on")
                if tot is not None:
                    with_shots += 1
                    sot_total += on or 0
                    best.append((tot or 0, on or 0, p["player"]["name"]))
        best.sort(reverse=True)
        top = ", ".join(f"{n} {t}/{o}" for t, o, n in best[:3])
        out.append(f"   {y}: {name} · {players} played · {with_shots} had a shot · "
                   f"{sot_total} on target · top: {top or '-'}")
    out.append(f"({api.used} requests used)")
    return "\n".join(out)


# ------------------------------------------------------------------ download (Pro plan)

def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS af_fix (fixture_id INTEGER PRIMARY KEY, league INTEGER, season INTEGER,
                  date TEXT, home TEXT, away TEXT, home_id INTEGER, away_id INTEGER, status TEXT, gh INTEGER,
                  ga INTEGER, referee TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS af_fix_d ON af_fix (league, date)")
    db.execute("""CREATE TABLE IF NOT EXISTS af_pl (fixture_id INTEGER, team_id INTEGER, team TEXT, player_id INTEGER,
                  player TEXT, position TEXT, sub INTEGER, minutes INTEGER, shots INTEGER, sot INTEGER,
                  fouls_c INTEGER, fouls_d INTEGER, yellow INTEGER, red INTEGER, goals INTEGER, assists INTEGER,
                  PRIMARY KEY (fixture_id, player_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS af_pl_p ON af_pl (player_id)")
    db.execute("CREATE TABLE IF NOT EXISTS af_done (fixture_id INTEGER PRIMARY KEY)")
    db.commit()


def _i(x):
    try:
        return int(x) if x is not None else None
    except (TypeError, ValueError):
        return None


def fixture_rows(fx_json, league) -> list:
    out = []
    for f in fx_json.get("response") or []:
        fx, t, g, lg = f.get("fixture") or {}, f.get("teams") or {}, f.get("goals") or {}, f.get("league") or {}
        out.append((fx.get("id"), league, lg.get("season"), (fx.get("date") or "")[:16], (t.get("home") or {}).get("name"),
                    (t.get("away") or {}).get("name"), (t.get("home") or {}).get("id"), (t.get("away") or {}).get("id"),
                    (fx.get("status") or {}).get("short"), _i(g.get("home")), _i(g.get("away")), fx.get("referee")))
    return out


def player_rows(fid, pl_json) -> list:
    """Players who got on the pitch. API-Football leaves shots/fouls empty (null) when it was 0 -> stored as 0."""
    out = []
    for team in pl_json.get("response") or []:
        tm = team.get("team") or {}
        for p in team.get("players") or []:
            st = (p.get("statistics") or [{}])[0]
            gm = st.get("games") or {}
            mins = _i(gm.get("minutes"))
            if not mins:
                continue
            sh, fo, cd, go = st.get("shots") or {}, st.get("fouls") or {}, st.get("cards") or {}, st.get("goals") or {}
            out.append((fid, tm.get("id"), tm.get("name"), (p.get("player") or {}).get("id"),
                        (p.get("player") or {}).get("name"), gm.get("position"), 1 if gm.get("substitute") else 0,
                        mins, _i(sh.get("total")) or 0, _i(sh.get("on")) or 0, _i(fo.get("committed")) or 0,
                        _i(fo.get("drawn")) or 0, _i(cd.get("yellow")) or 0, _i(cd.get("red")) or 0,
                        _i(go.get("total")) or 0, _i(go.get("assists")) or 0))
    return out


def download(db, api: ApiFootball, first: int = 2014, last: int | None = None, league: int = PL,
             say=print, keep_spare: int = 20) -> str:
    """Fixture lists + player stats for every finished match, oldest season first. Resumable; stops before the
    day's request limit (keep_spare left over)."""
    from datetime import date as _date
    ensure(db)
    st = api.get("status").get("response") or {}
    req = st.get("requests") or {} if isinstance(st, dict) else {}
    plan = ((st.get("subscription") or {}).get("plan") if isinstance(st, dict) else None) or "?"
    left = (req.get("limit_day") or 100) - (req.get("current") or 0)
    if plan.lower() != "free":
        api.pause = 0.25  # Pro: 300 a minute
    say(f"plan {plan} · {left} requests left today")
    if last is None:
        t = _date.today()
        last = t.year if t.month >= 7 else t.year - 1
    done = {f for (f,) in db.execute("SELECT fixture_id FROM af_done")}
    fetched = 0
    for y in range(first, last + 1):
        if left <= keep_spare:
            break
        fx = api.get("fixtures", league=league, season=y)
        left -= 1
        if _errors(fx):
            say(f"{y}: {_errors(fx)}")
            continue
        rows = fixture_rows(fx, league)
        db.executemany("INSERT OR REPLACE INTO af_fix VALUES (" + ",".join("?" * 12) + ")", rows)
        db.commit()
        todo = [r[0] for r in rows if r[8] in ("FT", "AET", "PEN") and r[0] not in done]
        say(f"{y}/{(y + 1) % 100:02d}: {len(rows)} fixtures, {len(todo)} to fetch")
        for i, fid in enumerate(todo, 1):
            if left <= keep_spare:
                say(f"stopping: {left} requests left today - run again tomorrow, it carries on")
                break
            pj = api.get("fixtures/players", fixture=fid)
            left -= 1
            fetched += 1
            if _errors(pj):
                say(f"   fixture {fid}: {_errors(pj)}")
                continue
            db.executemany("INSERT OR REPLACE INTO af_pl VALUES (" + ",".join("?" * 16) + ")", player_rows(fid, pj))
            db.execute("INSERT OR IGNORE INTO af_done VALUES (?)", (fid,))
            if i % 50 == 0:
                db.commit()
                say(f"   {y}: {i}/{len(todo)}")
        db.commit()
    n_fix = db.execute("SELECT COUNT(*) FROM af_done").fetchone()[0]
    n_pl = db.execute("SELECT COUNT(*) FROM af_pl").fetchone()[0]
    per = db.execute("SELECT f.season, COUNT(DISTINCT f.fixture_id), SUM(p.shots), SUM(p.sot) FROM af_fix f "
                     "JOIN af_pl p USING (fixture_id) GROUP BY f.season ORDER BY f.season").fetchall()
    lines = [f"done: {fetched} matches fetched now · {n_fix} matches stored · {n_pl} player-match rows",
             "per season (matches · shots · on target): " +
             " ".join(f"{s}:{m}·{sh}·{so}" for s, m, sh, so in per)]
    return "\n".join(lines)
