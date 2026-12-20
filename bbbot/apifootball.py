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


# ------------------------------------------------------------------ quick player shots table (NOT yet backtested)

def player_table(db, home: str, away: str, last_n: int = 10, min_apps: int = 3) -> str:
    """Each player's chance of 1+ shot, 2+ shots, 1+ on target for home v away: recent shots / SOT per 90 (last_n
    appearances) x expected minutes (average of last 5) x how many shots the opponent concedes vs the league.
    Poisson. A sensible first estimate - not yet tested on past seasons."""
    import math

    ensure(db)

    def team_id(name):
        r = db.execute("SELECT home_id, home FROM af_fix WHERE home LIKE ? ORDER BY date DESC LIMIT 1",
                       (f"%{name}%",)).fetchone()
        return r if r else (None, None)

    def conceded(tid):
        rows = db.execute("""SELECT f.fixture_id, SUM(p.shots), SUM(p.sot) FROM af_fix f JOIN af_pl p
                             ON p.fixture_id = f.fixture_id AND p.team_id != ?
                             WHERE (f.home_id = ? OR f.away_id = ?) GROUP BY f.fixture_id
                             ORDER BY f.date DESC LIMIT 10""", (tid, tid, tid)).fetchall()
        return (sum(r[1] for r in rows) / len(rows), sum(r[2] for r in rows) / len(rows)) if rows else (None, None)

    lg = db.execute("""SELECT AVG(s), AVG(o) FROM (SELECT f.fixture_id, p.team_id, SUM(p.shots) s, SUM(p.sot) o
                       FROM af_fix f JOIN af_pl p USING (fixture_id) WHERE f.date >= date('now', '-400 days')
                       GROUP BY f.fixture_id, p.team_id)""").fetchone()
    out = []
    ids = {}
    for nm in (home, away):
        tid, full = team_id(nm)
        if not tid:
            return f"no team matching '{nm}' in the downloaded fixtures - run apifdl --from=2025 first"
        ids[nm] = (tid, full)

    def conceded_pos(tid):
        """Shots / SOT the team concedes per match to each shooter position (D, M, F), last 10 matches."""
        rows = db.execute("""SELECT p.position, COUNT(DISTINCT f.fixture_id), SUM(p.shots), SUM(p.sot)
                             FROM (SELECT fixture_id FROM af_fix WHERE (home_id = ? OR away_id = ?)
                                   AND fixture_id IN (SELECT fixture_id FROM af_done)
                                   ORDER BY date DESC LIMIT 10) f10
                             JOIN af_fix f ON f.fixture_id = f10.fixture_id
                             JOIN af_pl p ON p.fixture_id = f.fixture_id AND p.team_id != ?
                             GROUP BY p.position""", (tid, tid, tid)).fetchall()
        nm = db.execute("""SELECT COUNT(*) FROM (SELECT fixture_id FROM af_fix WHERE (home_id = ? OR away_id = ?)
                           AND fixture_id IN (SELECT fixture_id FROM af_done) ORDER BY date DESC LIMIT 10)""",
                        (tid, tid)).fetchone()[0] or 1
        return {r[0]: (r[2] / nm, r[3] / nm) for r in rows}, nm

    lgp = {r[0]: (r[1], r[2]) for r in db.execute(
        """SELECT pos, AVG(s), AVG(o) FROM (SELECT f.fixture_id, p.team_id, p.position pos, SUM(p.shots) s,
           SUM(p.sot) o FROM af_fix f JOIN af_pl p USING (fixture_id) WHERE f.date >= date('now', '-400 days')
           GROUP BY f.fixture_id, p.team_id, p.position) GROUP BY pos""")}
    SHRINK = 5  # matches' worth of league average mixed in

    def pos_factor(cp, nm, pos, which):
        lv = (lgp.get(pos) or (0, 0))[which]
        if not lv:
            return None
        v = (cp.get(pos) or (0, 0))[which]
        return (v * nm + lv * SHRINK) / ((nm + SHRINK) * lv)

    def main_pos(pid):
        r = db.execute("""SELECT p.position, COUNT(*) c FROM af_pl p JOIN af_fix f USING (fixture_id)
                          WHERE p.player_id = ? GROUP BY p.position ORDER BY c DESC LIMIT 1""", (pid,)).fetchone()
        return r[0] if r else None

    def pois_ge(lam, k):
        return 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k))
    for me, opp in ((home, away), (away, home)):
        tid, full = ids[me]
        otid, ofull = ids[opp]
        cs, co = conceded(otid)
        f_sh = (cs / lg[0]) if cs and lg[0] else 1.0
        f_on = (co / lg[1]) if co and lg[1] else 1.0
        cp, nm = conceded_pos(otid)
        out.append(f"⚽ {full} (v {ofull}: they concede {cs or 0:.1f} shots / {co or 0:.1f} on target a game · "
                   f"league {lg[0] or 0:.1f} / {lg[1] or 0:.1f} → x{f_sh:.2f} / x{f_on:.2f})")
        fp = {ps: (pos_factor(cp, nm, ps, 0), pos_factor(cp, nm, ps, 1)) for ps in ("D", "M", "F")}
        out.append(f"   {ofull} concede by shooter position (shots / on target vs league, last {nm}): " +
                   " · ".join(f"{ps} x{a:.2f}/x{b:.2f}" for ps, (a, b) in fp.items() if a is not None and b is not None))
        out.append("   player          pos apps mins/g sh/90 sot/90 | exp sh  1+sh  2+sh  1+sot")
        players = db.execute("""SELECT p.player_id, p.player FROM af_pl p JOIN af_fix f USING (fixture_id)
                                WHERE p.team_id = ? AND f.date >= date('now', '-60 days')
                                GROUP BY p.player_id ORDER BY SUM(p.minutes) DESC""", (tid,)).fetchall()
        rows = []
        for pid, pname in players:
            apps = db.execute("""SELECT p.minutes, p.shots, p.sot FROM af_pl p JOIN af_fix f USING (fixture_id)
                                 WHERE p.player_id = ? ORDER BY f.date DESC LIMIT ?""", (pid, last_n)).fetchall()
            if len(apps) < min_apps:
                continue
            mins = sum(a[0] for a in apps)
            if mins < 180:
                continue
            sh90, on90 = sum(a[1] for a in apps) / mins * 90, sum(a[2] for a in apps) / mins * 90
            exp_min = sum(a[0] for a in apps[:5]) / min(5, len(apps))
            pos = main_pos(pid) or "?"
            ps_, po_ = fp.get(pos, (None, None))
            lam_s = sh90 * exp_min / 90 * (ps_ if ps_ is not None else f_sh)
            lam_o = on90 * exp_min / 90 * (po_ if po_ is not None else f_on)
            rows.append((lam_s, f"   {pname[:15]:15} {pos:>3} {len(apps):4} {exp_min:6.0f} {sh90:5.1f} {on90:6.1f} | "
                                f"{lam_s:6.2f} {pois_ge(lam_s, 1):5.0%} {pois_ge(lam_s, 2):5.0%} {pois_ge(lam_o, 1):5.0%}"))
        rows.sort(key=lambda r: -r[0])
        out += [r for _, r in rows]
        out.append("")
    out.append("Adjusted by what the opponent concedes to the player's position (shrunk 5 matches to the league).")
    out.append("Chances assume he plays his usual minutes - check the team news. Not yet backtested.")
    return "\n".join(out)


def fouls_table(db, home: str, away: str, last_n: int = 10, min_apps: int = 3) -> str:
    """Each player's chance of 1+ / 2+ fouls committed v this opponent: recent fouls per 90 x expected minutes x how
    much the opponent's players IN THE AREA HE COVERS get fouled (his D v their F, M v M, F v D), last 10 matches,
    shrunk 5 matches to the league. Poisson. Not yet backtested."""
    import math
    ensure(db)
    MIRROR = {"D": "F", "M": "M", "F": "D"}

    def team(name):
        return db.execute("SELECT home_id, home FROM af_fix WHERE home LIKE ? ORDER BY date DESC LIMIT 1",
                          (f"%{name}%",)).fetchone()

    def drawn_pos(tid):
        f10 = """SELECT fixture_id FROM af_fix WHERE (home_id = ? OR away_id = ?)
                 AND fixture_id IN (SELECT fixture_id FROM af_done) ORDER BY date DESC LIMIT 10"""
        nm = db.execute(f"SELECT COUNT(*) FROM ({f10})", (tid, tid)).fetchone()[0] or 1
        rows = db.execute(f"""SELECT p.position, SUM(p.fouls_d) FROM ({f10}) f JOIN af_pl p
                              ON p.fixture_id = f.fixture_id AND p.team_id = ? GROUP BY p.position""",
                          (tid, tid, tid)).fetchall()
        return {r[0]: r[1] / nm for r in rows}, nm
    lg = {r[0]: r[1] for r in db.execute(
        """SELECT pos, AVG(d) FROM (SELECT f.fixture_id, p.team_id, p.position pos, SUM(p.fouls_d) d
           FROM af_fix f JOIN af_pl p USING (fixture_id) WHERE f.date >= date('now', '-400 days')
           GROUP BY f.fixture_id, p.team_id, p.position) GROUP BY pos""")}

    def pois_ge(lam, k):
        return 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k))
    ids = {}
    for nm_ in (home, away):
        r = team(nm_)
        if not r:
            return f"no team matching '{nm_}' - run apifdl --from=2025 first"
        ids[nm_] = r
    out = []
    for me, opp in ((home, away), (away, home)):
        tid, full = ids[me]
        otid, ofull = ids[opp]
        dp, nm = drawn_pos(otid)
        fac = {}
        for pos, opos in MIRROR.items():
            lv = lg.get(opos)
            if lv:
                fac[pos] = (dp.get(opos, 0) * nm + lv * 5) / ((nm + 5) * lv)
        out.append(f"🟨 {full} FOULS COMMITTED (v {ofull}: their players get fouled vs league - "
                   f"F x{fac.get('D', 1):.2f} (faced by our D) · M x{fac.get('M', 1):.2f} · "
                   f"D x{fac.get('F', 1):.2f} (faced by our F), last {nm})")
        out.append("   player          pos apps mins/g fouls/90 | exp   1+    2+   (yellows/90)")
        players = db.execute("""SELECT p.player_id, p.player FROM af_pl p JOIN af_fix f USING (fixture_id)
                                WHERE p.team_id = ? AND f.date >= date('now', '-60 days')
                                GROUP BY p.player_id ORDER BY SUM(p.minutes) DESC""", (tid,)).fetchall()
        rows = []
        for pid, pname in players:
            apps = db.execute("""SELECT p.minutes, p.fouls_c, p.yellow FROM af_pl p JOIN af_fix f USING (fixture_id)
                                 WHERE p.player_id = ? ORDER BY f.date DESC LIMIT ?""", (pid, last_n)).fetchall()
            mins = sum(a[0] for a in apps)
            if len(apps) < min_apps or mins < 180:
                continue
            pos = (db.execute("""SELECT position, COUNT(*) c FROM af_pl WHERE player_id = ? GROUP BY position
                                 ORDER BY c DESC LIMIT 1""", (pid,)).fetchone() or ("?",))[0]
            if pos == "G":
                continue
            f90 = sum(a[1] for a in apps) / mins * 90
            y90 = sum(a[2] for a in apps) / mins * 90
            exp_min = sum(a[0] for a in apps[:5]) / min(5, len(apps))
            lam = f90 * exp_min / 90 * fac.get(pos, 1.0)
            rows.append((lam, f"   {pname[:15]:15} {pos:>3} {len(apps):4} {exp_min:6.0f} {f90:8.1f} | {lam:4.2f} "
                              f"{pois_ge(lam, 1):5.0%} {pois_ge(lam, 2):5.0%}   ({y90:.2f})"))
        rows.sort(key=lambda r: -r[0])
        out += [r for _, r in rows] + [""]
    out.append("Chances assume usual minutes - adjust for the line-ups. Not yet backtested.")
    return "\n".join(out)


# ------------------------------------------------------------------ team match stats + line-ups (manager, formation)

STAT_COLS = {"Shots on Goal": "sot", "Shots off Goal": "soff", "Total Shots": "shots", "Blocked Shots": "blocked",
             "Shots insidebox": "inside", "Shots outsidebox": "outside", "Fouls": "fouls", "Corner Kicks": "corners",
             "Offsides": "offsides", "Ball Possession": "poss", "Yellow Cards": "yellow", "Red Cards": "red",
             "Goalkeeper Saves": "saves", "Total passes": "passes", "Passes accurate": "passes_acc",
             "Passes %": "pass_pct", "expected_goals": "xg"}


def ensure_extras(db) -> None:
    cols = ", ".join(f"{c} REAL" for c in STAT_COLS.values())
    db.execute(f"""CREATE TABLE IF NOT EXISTS af_tstat (fixture_id INTEGER, team_id INTEGER, {cols},
                   PRIMARY KEY (fixture_id, team_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS af_lineup (fixture_id INTEGER, team_id INTEGER, formation TEXT,
                  coach_id INTEGER, coach TEXT, PRIMARY KEY (fixture_id, team_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS af_start (fixture_id INTEGER, team_id INTEGER, player_id INTEGER,
                  pos TEXT, grid TEXT, starter INTEGER, PRIMARY KEY (fixture_id, player_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS af_lineup_c ON af_lineup (coach_id)")
    db.execute("CREATE TABLE IF NOT EXISTS af_done_x (fixture_id INTEGER PRIMARY KEY)")
    db.commit()


def _num(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip().rstrip("%")
        if not v:
            return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def stat_rows(fid, js) -> list:
    out = []
    for t in js.get("response") or []:
        vals = {STAT_COLS[s["type"]]: _num(s.get("value")) for s in t.get("statistics") or [] if s.get("type") in STAT_COLS}
        out.append((fid, (t.get("team") or {}).get("id"), *[vals.get(c) for c in STAT_COLS.values()]))
    return out


def lineup_rows(fid, js):
    lu, st = [], []
    for t in js.get("response") or []:
        tid = (t.get("team") or {}).get("id")
        co = t.get("coach") or {}
        lu.append((fid, tid, t.get("formation"), co.get("id"), co.get("name")))
        for key, starter in (("startXI", 1), ("substitutes", 0)):
            for p in t.get(key) or []:
                pl = p.get("player") or {}
                if pl.get("id"):
                    st.append((fid, tid, pl.get("id"), pl.get("pos"), pl.get("grid"), starter))
    return lu, st


def download_extras(db, api: ApiFootball, say=print, keep_spare: int = 20) -> str:
    """Team stats + line-ups for every match already in af_done, newest first. 2 requests a match. Resumable."""
    ensure(db)
    ensure_extras(db)
    st = api.get("status").get("response") or {}
    req = (st.get("requests") or {}) if isinstance(st, dict) else {}
    plan = ((st.get("subscription") or {}).get("plan") if isinstance(st, dict) else None) or "?"
    left = (req.get("limit_day") or 100) - (req.get("current") or 0)
    if plan.lower() != "free":
        api.pause = 0.25
    todo = [f for (f,) in db.execute("""SELECT d.fixture_id FROM af_done d JOIN af_fix f USING (fixture_id)
                                       WHERE d.fixture_id NOT IN (SELECT fixture_id FROM af_done_x)
                                       ORDER BY f.date DESC""")]
    say(f"plan {plan} · {left} requests left today · {len(todo)} matches need stats + line-ups "
        f"(~{2 * len(todo)} requests)")
    n = 0
    for i, fid in enumerate(todo, 1):
        if left - 2 < keep_spare:
            say(f"stopping: {left} requests left today - run the same command tomorrow, it carries on")
            break
        sj = api.get("fixtures/statistics", fixture=fid)
        lj = api.get("fixtures/lineups", fixture=fid)
        left -= 2
        if _errors(sj) or _errors(lj):
            say(f"   fixture {fid}: {_errors(sj) or _errors(lj)}")
            continue
        db.executemany("INSERT OR REPLACE INTO af_tstat VALUES (" + ",".join("?" * (2 + len(STAT_COLS))) + ")",
                       stat_rows(fid, sj))
        lu, stt = lineup_rows(fid, lj)
        db.executemany("INSERT OR REPLACE INTO af_lineup VALUES (?,?,?,?,?)", lu)
        db.executemany("INSERT OR REPLACE INTO af_start VALUES (?,?,?,?,?,?)", stt)
        db.execute("INSERT OR IGNORE INTO af_done_x VALUES (?)", (fid,))
        n += 1
        if i % 50 == 0:
            db.commit()
            say(f"   {i}/{len(todo)}")
    db.commit()
    have = db.execute("SELECT COUNT(*) FROM af_done_x").fetchone()[0]
    total = db.execute("SELECT COUNT(*) FROM af_done").fetchone()[0]
    seasons = db.execute("""SELECT f.season, COUNT(*), COUNT(DISTINCT l.coach_id) FROM af_done_x x
                            JOIN af_fix f USING (fixture_id) LEFT JOIN af_lineup l USING (fixture_id)
                            GROUP BY f.season ORDER BY f.season""").fetchall()
    return (f"stats + line-ups: {n} matches fetched now · {have}/{total} done\n"
            "per season (team rows · managers): " + " ".join(f"{s}:{c}·{m}" for s, c, m in seasons))
