"""Betfair historic (BASIC, free) football MATCH_ODDS -> football.sqlite, linked to football-data matches.

Per market we keep the exchange last-traded price for home / draw / away at 09:00 UK on match day, 60 minutes before
and 5 minutes before kick-off, plus the winner. Countries = those of our 22 leagues (cups and other divisions come
too; only markets that link to a football-data match are used). Resumable like bfhistdl (done files remembered).

There is no BSP in football - the exchange price near kick-off is the no-limits price to test against, after
commission (charged on net winnings)."""
from __future__ import annotations

import bz2
import json
import logging
import os
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
SLEEP = 1.0
WORKERS = 4  # parallel file downloads (1 at a time ≈ 1.5 days for 2016-2026; 6 caused failed downloads)
COUNTRIES = ["GB", "DE", "IT", "ES", "FR", "NL", "BE", "PT", "TR", "GR"]
DIV_COUNTRY = {"E": "GB", "S": "GB", "D": "DE", "I": "IT", "F": "FR", "N": "NL", "B": "BE", "P": "PT", "T": "TR",
               "G": "GR"}


def _ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS bf_mo (market_id TEXT PRIMARY KEY, day TEXT, ko TEXT, event TEXT,
                  home TEXT, away TEXT, country TEXT, winner INTEGER, hm REAL, dm REAL, am REAL, h60 REAL, d60 REAL,
                  a60 REAL, h5 REAL, d5 REAL, a5 REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS bf_mo_day ON bf_mo (day, country)")
    db.execute("CREATE TABLE IF NOT EXISTS bf_mo_files (path TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS bf_link (div TEXT, date TEXT, home TEXT, away TEXT, market_id TEXT,
                  PRIMARY KEY (div, date, home, away))""")
    db.commit()


def parse(lines) -> tuple | None:
    """One MATCH_ODDS stream file -> one row, or None."""
    defn, mid, ticks = {}, None, {}
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            if mc.get("marketDefinition"):
                d = mc["marketDefinition"]
                # the last definition has the final runner statuses (WINNER)
                defn = d
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks.setdefault(rc["id"], []).append((pt, rc["ltp"]))
    if not defn or defn.get("marketType") != "MATCH_ODDS" or not mid:
        return None
    event = defn.get("eventName") or ""
    if " v " not in event:
        return None
    home, away = (x.strip() for x in event.split(" v ", 1))
    try:
        ko = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    local = ko.astimezone(UK)
    morning = datetime(local.year, local.month, local.day, 9, 0, tzinfo=UK)
    runners = defn.get("runners") or []
    order = {}
    for r in runners:
        nm = (r.get("name") or "").strip()
        if nm.lower() in ("the draw", "draw"):
            order[1] = r
        elif nm == home and 0 not in order:
            order[0] = r
        elif nm == away and 2 not in order:
            order[2] = r
    if len(order) < 3:  # names differ from the event name - fall back to runner order (home, away, draw)
        rs = sorted(runners, key=lambda r: r.get("sortPriority", 9))
        if len(rs) != 3:
            return None
        order = {0: rs[0], 2: rs[1], 1: rs[2]}
    winner = next((i for i, r in order.items() if r.get("status") == "WINNER"), None)

    def snap(t, i):
        ms = t.timestamp() * 1000
        if t >= ko:
            return None
        before = [p for (tt, p) in ticks.get(order[i].get("id"), []) if tt <= ms]
        return before[-1] if before else None

    vals = []
    for t in (morning, ko - timedelta(minutes=60), ko - timedelta(minutes=5)):
        vals += [snap(t, 0), snap(t, 1), snap(t, 2)]
    return (mid, local.date().isoformat(), ko.isoformat(), event, home, away, defn.get("countryCode") or "",
            winner, *vals)


def _file_list(bf, a: date, b: date, errors: Counter):
    """File list for a date span; on error retry, then fall back to day by day (a month request can be refused)."""
    def ask(x, y):
        return bf.client.historic.get_file_list(
            "Soccer", "Basic Plan", str(x.day), str(x.month), str(x.year), str(y.day), str(y.month), str(y.year),
            market_types_collection=["MATCH_ODDS"], countries_collection=COUNTRIES, file_type_collection=["M"])
    for attempt in range(2):
        try:
            return ask(a, b)
        except Exception as e:  # noqa: BLE001
            last = str(e)[:160]
            time.sleep(SLEEP * (2 + 3 * attempt))
    errors["month list: " + last] += 1
    files, d = [], a
    while d <= b:
        try:
            files += ask(d, d)
        except Exception as e:  # noqa: BLE001
            errors["day list: " + str(e)[:160]] += 1
        d += timedelta(days=1)
    return files


def download(db, bf, start: date, end: date, errors: Counter | None = None) -> int:
    _ensure(db)
    errors = Counter() if errors is None else errors
    done = {p for (p,) in db.execute("SELECT path FROM bf_mo_files")}
    tmp = tempfile.mkdtemp(prefix="bffb")
    n = 0
    m = date(start.year, start.month, 1)
    while m <= end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        last = min(end, nxt - timedelta(days=1))
        files = _file_list(bf, m, last, errors)
        todo = [f for f in files if f not in done]
        log.info("bffb %s: %d files (%d new)", m.strftime("%Y-%m"), len(files), len(todo))
        batch, paths = [], []

        def fetch(path):
            for attempt in range(3):
                try:
                    local = bf.client.historic.download_file(path, store_directory=tmp)
                    break
                except Exception:  # noqa: BLE001
                    if attempt == 2:
                        raise
                    time.sleep(1 + 2 * attempt)
            try:
                with bz2.open(local, "rt") as fh:
                    return parse(fh)
            finally:
                os.remove(local)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(fetch, p): p for p in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                path = futs[fut]
                try:
                    row = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors["download: " + str(e)[:120]] += 1
                    continue
                if row:
                    batch.append(row)
                paths.append((path,))
                n += 1
                if i % 500 == 0:
                    _flush(db, batch, paths)
                    batch, paths = [], []
                    log.info("bffb %s: %d/%d", m.strftime("%Y-%m"), i, len(todo))
                    bf.keep_alive()
        _flush(db, batch, paths)
        m = nxt
    return n


def _flush(db, batch, paths):
    db.executemany("INSERT OR REPLACE INTO bf_mo VALUES (" + ",".join("?" * 17) + ")", batch)
    db.executemany("INSERT OR IGNORE INTO bf_mo_files VALUES (?)", paths)
    db.commit()


@lru_cache(maxsize=200000)
def _sim(a: str, b: str) -> float:
    from .xg import sim
    return sim(a, b)


def link(db) -> str:
    """Pair football-data matches with Betfair markets (same country, date ±1, team-name similarity + learned map)."""
    _ensure(db)
    by_day = defaultdict(list)
    for mid, day, home, away, cc in db.execute("SELECT market_id, day, home, away, country FROM bf_mo"):
        by_day[(day, cc)].append((mid, home, away))
    from .football import LEAGUES
    out, total_rows = [], 0
    for div in LEAGUES:
        cc = DIV_COUNTRY.get(div[0])
        fbm = db.execute("SELECT date, home, away FROM fb WHERE div=? AND date>='2016-01-01'", (div,)).fetchall()
        votes = defaultdict(Counter)
        cands = []
        for d, home, away in fbm:
            best = None
            dd = date.fromisoformat(d)
            for k in (0, -1, 1):
                for mid, bh, ba in by_day.get(((dd + timedelta(days=k)).isoformat(), cc), []):
                    sc = _sim(home, bh) + _sim(away, ba)
                    if best is None or sc > best[0]:
                        best = (sc, mid, bh, ba)
            if best and best[0] >= 1.2:
                cands.append((d, home, away, best))
                if best[0] >= 1.6:
                    votes[home][best[2]] += 1
                    votes[away][best[3]] += 1
        nmap = {k: c.most_common(1)[0][0] for k, c in votes.items()}
        rows = [(div, d, h, a, b[1]) for d, h, a, b in cands
                if b[0] >= 1.6 or (nmap.get(h) == b[2] and nmap.get(a) == b[3])]
        db.executemany("INSERT OR REPLACE INTO bf_link VALUES (?,?,?,?,?)", rows)
        db.commit()
        total_rows += len(rows)
        if fbm:
            out.append(f" {LEAGUES[div]:15} linked {len(rows)}/{len(fbm)} ({len(rows) / len(fbm):.0%})")
    return f"Linked {total_rows} matches to Betfair markets (2016 on):\n" + "\n".join(out)


def schedules(db, div: str) -> dict:
    """football-data team -> sorted kick-off dates of EVERY Betfair-listed match it played (league, cups, Europe at
    venues in our countries). Names come from the league matches already linked (bf_link). {} if nothing downloaded."""
    _ensure(db)
    cc = DIV_COUNTRY.get(div[0])
    votes = defaultdict(Counter)
    for home, away, bh, ba in db.execute(
            "SELECT l.home, l.away, m.home, m.away FROM bf_link l JOIN bf_mo m ON m.market_id=l.market_id "
            "WHERE l.div=?", (div,)):
        votes[home][bh] += 1
        votes[away][ba] += 1
    if not votes:
        return {}
    name = {t: c.most_common(1)[0][0] for t, c in votes.items()}
    by_bf = defaultdict(set)
    for day, home, away in db.execute("SELECT day, home, away FROM bf_mo WHERE country=?", (cc,)):
        by_bf[home].add(day)
        by_bf[away].add(day)
    return {t: sorted(by_bf.get(b, ())) for t, b in name.items()}
