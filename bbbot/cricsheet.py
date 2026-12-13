"""Cricsheet (free, cricsheet.org) ball-by-ball JSON -> cricket.sqlite, limited-overs matches only.

One download (all_json.zip, every match Cricsheet has). We keep compact rows and the zip itself, so we can re-parse
for ball-level features (powerplay / death overs etc.) later without downloading again.
  cm - one row per match: date, competition, teams, venue, toss, result, both innings' runs / wickets / legal balls
  cp - one row per player per match (the playing XI): batting runs / balls / out, bowling balls / runs / wickets
Super overs are ignored for the innings totals; the result is Cricsheet's (a tie decided by a super over keeps
result='tie' with the super-over winner in `winner`)."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import zipfile

log = logging.getLogger(__name__)
URL = "https://cricsheet.org/downloads/all_json.zip"
KEEP = {"T20", "IT20", "ODI", "ODM"}
NOT_BOWLER = {"run out", "retired hurt", "retired out", "retired not out", "obstructing the field"}


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=300)
    ensure(db)
    return db


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS cm (match_id TEXT PRIMARY KEY, day TEXT, season TEXT, comp TEXT,
                  gender TEXT, mtype TEXT, overs INTEGER, team1 TEXT, team2 TEXT, venue TEXT, city TEXT,
                  toss_win TEXT, toss_dec TEXT, winner TEXT, result TEXT, method TEXT, bat1 TEXT,
                  r1 INTEGER, w1 INTEGER, b1 INTEGER, r2 INTEGER, w2 INTEGER, b2 INTEGER, target INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS cm_day ON cm (day)")
    db.execute("""CREATE TABLE IF NOT EXISTS cp (match_id TEXT, team TEXT, pid TEXT, name TEXT, bat_r INTEGER,
                  bat_b INTEGER, bat_out INTEGER, bowl_b INTEGER, bowl_r INTEGER, bowl_w INTEGER,
                  PRIMARY KEY (match_id, pid))""")
    db.execute("CREATE INDEX IF NOT EXISTS cp_pid ON cp (pid)")
    # running score at the end of every over: innings 1/2, overs completed, runs, wickets (for overs-runs lines)
    db.execute("""CREATE TABLE IF NOT EXISTS co (match_id TEXT, inn INTEGER, ovr INTEGER, runs INTEGER, wkts INTEGER,
                  PRIMARY KEY (match_id, inn, ovr))""")
    db.commit()


def download(path: str, max_age_h: float = 20) -> bool:
    """Fetch all_json.zip unless the copy on disk is recent. Returns True if a new file was downloaded."""
    import requests

    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_h * 3600:
        return False
    tmp = path + ".part"
    with requests.get(URL, stream=True, timeout=120, headers={"User-Agent": "bbbot-cricket/1.0"}) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    zipfile.ZipFile(tmp).testzip()
    os.replace(tmp, path)
    return True


def parse(d: dict, match_id: str):
    """One Cricsheet JSON match -> (cm row, [cp rows]) or None (not limited overs / no teams)."""
    info = d.get("info") or {}
    if info.get("match_type") not in KEEP or len(info.get("teams") or []) != 2:
        return None
    t1, t2 = info["teams"]
    reg = (info.get("registry") or {}).get("people") or {}
    out = info.get("outcome") or {}
    toss = info.get("toss") or {}
    inns = [i for i in d.get("innings") or [] if not i.get("super_over")]
    players: dict[str, list] = {}  # name -> [team, bat_r, bat_b, out, bowl_b, bowl_r, bowl_w]
    for team, names in (info.get("players") or {}).items():
        for n in names:
            players[n] = [team, 0, 0, 0, 0, 0, 0]
    tot = []
    for inn in inns[:2]:
        bat_team = inn.get("team")
        bowl_team = t2 if bat_team == t1 else t1
        r = w = b = 0
        for ov in inn.get("overs") or []:
            for dl in ov.get("deliveries") or []:
                runs = dl.get("runs") or {}
                ex = dl.get("extras") or {}
                legal = "wides" not in ex and "noballs" not in ex
                r += runs.get("total", 0)
                b += legal
                bat = players.setdefault(dl.get("batter"), [bat_team, 0, 0, 0, 0, 0, 0])
                bat[1] += runs.get("batter", 0)
                bat[2] += "wides" not in ex
                bowl = players.setdefault(dl.get("bowler"), [bowl_team, 0, 0, 0, 0, 0, 0])
                bowl[4] += legal
                bowl[5] += runs.get("batter", 0) + ex.get("wides", 0) + ex.get("noballs", 0)
                for wk in dl.get("wickets") or []:
                    w += wk.get("kind") not in ("retired hurt", "retired not out")
                    po = players.get(wk.get("player_out"))
                    if po:
                        po[3] = 1
                    if wk.get("kind") not in NOT_BOWLER:
                        bowl[6] += 1
        tot.append((bat_team, r, w, b))
    while len(tot) < 2:
        tot.append((None, None, None, None))
    target = ((inns[1].get("target") or {}).get("runs") if len(inns) > 1 else None)
    dates = info.get("dates") or [""]
    ev = info.get("event") or {}
    comp = ev.get("name") if isinstance(ev, dict) else str(ev)
    result = out.get("result") or ("win" if out.get("winner") else None)
    winner = out.get("winner") or out.get("eliminator")
    row = (match_id, dates[0], str(info.get("season") or ""), comp or "", info.get("gender") or "",
           info.get("match_type"), info.get("overs"), t1, t2, info.get("venue") or "", info.get("city") or "",
           toss.get("winner"), toss.get("decision"), winner, result, out.get("method"), tot[0][0],
           tot[0][1], tot[0][2], tot[0][3], tot[1][1], tot[1][2], tot[1][3], target)
    prow = [(match_id, p[0], reg.get(n, n), n, *p[1:]) for n, p in players.items() if n]
    return row, prow


def overs_rows(d: dict, match_id: str) -> list[tuple]:
    rows = []
    inns = [i for i in d.get("innings") or [] if not i.get("super_over")]
    for k, inn in enumerate(inns[:2], 1):
        r = w = 0
        for ov in inn.get("overs") or []:
            for dl in ov.get("deliveries") or []:
                r += (dl.get("runs") or {}).get("total", 0)
                w += sum(wk.get("kind") not in ("retired hurt", "retired not out") for wk in dl.get("wickets") or [])
            rows.append((match_id, k, int(ov.get("over", 0)) + 1, r, w))
    return rows


def build_overs(db, zip_path: str) -> int:
    """Fill co for stored matches that don't have it yet (one pass over the zip)."""
    ensure(db)
    want = {m for (m,) in db.execute("SELECT match_id FROM cm WHERE match_id NOT IN (SELECT DISTINCT match_id FROM co)")}
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            mid = os.path.basename(name)[:-5]
            if not name.endswith(".json") or mid not in want:
                continue
            try:
                db.executemany("INSERT OR REPLACE INTO co VALUES (?,?,?,?,?)", overs_rows(json.loads(z.read(name)), mid))
            except Exception as e:  # noqa: BLE001
                log.warning("cricsheet overs %s: %s", name, str(e)[:120])
                continue
            n += 1
            if n % 2000 == 0:
                db.commit()
    db.commit()
    return n


def build(db, zip_path: str) -> tuple[int, int]:
    """Parse every new match in the zip. Returns (new limited-overs matches, files skipped)."""
    ensure(db)
    have = {m for (m,) in db.execute("SELECT match_id FROM cm")}
    new = skipped = 0
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.endswith(".json")]
        for i, name in enumerate(names, 1):
            mid = os.path.basename(name)[:-5]
            if mid in have:
                continue
            try:
                res = parse(json.loads(z.read(name)), mid)
            except Exception as e:  # noqa: BLE001
                log.warning("cricsheet %s: %s", name, str(e)[:120])
                res = None
            if not res:
                skipped += 1
                continue
            row, prow = res
            db.execute("INSERT OR REPLACE INTO cm VALUES (" + ",".join("?" * 24) + ")", row)
            db.executemany("INSERT OR REPLACE INTO cp VALUES (" + ",".join("?" * 10) + ")", prow)
            new += 1
            if new % 2000 == 0:
                db.commit()
                log.info("cricsheet: %d/%d files, %d new matches", i, len(names), new)
    db.commit()
    return new, skipped


def summary(db) -> str:
    rows = db.execute("""SELECT mtype, gender, comp, COUNT(*), MIN(day), MAX(day) FROM cm
                         WHERE mtype='T20' GROUP BY 1,2,3 HAVING COUNT(*)>=40 ORDER BY 4 DESC""").fetchall()
    n = db.execute("SELECT mtype, COUNT(*) FROM cm GROUP BY 1 ORDER BY 2 DESC").fetchall()
    out = ["Cricsheet stored: " + ", ".join(f"{t} {c}" for t, c in n), "Domestic T20 comps (40+ matches):"]
    out += [f"  {c} ({g[0]}): {k} matches {a[:4]}-{b[:4]}" for _, g, c, k, a, b in rows[:30]]
    return "\n".join(out)
