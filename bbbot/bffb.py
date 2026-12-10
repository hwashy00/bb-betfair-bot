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
import zlib
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from .football import COUNTRY

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
SLEEP = 1.0
WORKERS = 4  # parallel file downloads (1 at a time ≈ 1.5 days for 2016-2026; 6 caused failed downloads)
COUNTRIES = ["GB", "DE", "IT", "ES", "FR", "NL", "BE", "PT", "TR", "GR"]


def _ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS bf_mo (market_id TEXT PRIMARY KEY, day TEXT, ko TEXT, event TEXT,
                  home TEXT, away TEXT, country TEXT, winner INTEGER, hm REAL, dm REAL, am REAL, h60 REAL, d60 REAL,
                  a60 REAL, h5 REAL, d5 REAL, a5 REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS bf_mo_day ON bf_mo (day, country)")
    db.execute("CREATE TABLE IF NOT EXISTS bf_mo_files (path TEXT PRIMARY KEY)")
    # in-play: last traded price each minute from the moment the market went in-play (zlib-compressed JSON
    # [[home, draw, away], ...], minute 0 = kick-off; half-time is inside the path). No score in BASIC files -
    # goals / red cards show up as price jumps.
    db.execute("""CREATE TABLE IF NOT EXISTS bf_ip (market_id TEXT PRIMARY KEY, inplay_at TEXT, minutes INTEGER,
                  path BLOB)""")
    db.execute("""CREATE TABLE IF NOT EXISTS bf_link (div TEXT, date TEXT, home TEXT, away TEXT, market_id TEXT,
                  PRIMARY KEY (div, date, home, away))""")
    db.commit()


IP_MINUTES = 135  # kick-off to the end incl. half-time and stoppage


def parse(lines) -> tuple | None:
    """One MATCH_ODDS stream file -> one bf_mo row, or None. The in-play path is left in parse.last_ip."""
    parse.last_ip = None
    defn, mid, ticks = {}, None, {}
    inplay_at = closed_at = None
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            if mc.get("marketDefinition"):
                d = mc["marketDefinition"]
                if d.get("inPlay") and inplay_at is None and pt:
                    inplay_at = pt
                if d.get("status") == "CLOSED" and closed_at is None and pt:
                    closed_at = pt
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
    if inplay_at:
        end = min(closed_at or inplay_at + IP_MINUTES * 60000, inplay_at + IP_MINUTES * 60000)
        series = [ticks.get(order[i].get("id"), []) for i in (0, 1, 2)]
        idx, last, path = [0, 0, 0], [None, None, None], []
        minute = 0
        while inplay_at + minute * 60000 <= end:
            t = inplay_at + minute * 60000
            for k in range(3):
                s_ = series[k]
                while idx[k] < len(s_) and s_[idx[k]][0] <= t:
                    last[k] = s_[idx[k]][1]
                    idx[k] += 1
            path.append(list(last))
            minute += 1
        if any(any(x is not None for x in p) for p in path):
            parse.last_ip = (mid, datetime.fromtimestamp(inplay_at / 1000, UK).isoformat(), len(path),
                             zlib.compress(json.dumps(path, separators=(",", ":")).encode()))
    if parse.last_ip is None:
        parse.last_ip = (mid, None, 0, None)  # never traded in-play: remember, so it isn't refetched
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


def _file_list_daily(bf, a: date, b: date, errors: Counter):
    """Ask one day at a time: month-sized lists came back silently incomplete from 2017 on (2016 ≈ 3-4k markets a
    month, 2017+ ≈ 1-1.7k) while a single day returned everything."""
    files, d = [], a
    while d <= b:
        for attempt in range(3):
            try:
                files += bf.client.historic.get_file_list(
                    "Soccer", "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month),
                    str(d.year), market_types_collection=["MATCH_ODDS"], countries_collection=COUNTRIES,
                    file_type_collection=["M"])
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    errors["day list: " + str(e)[:160]] += 1
                time.sleep(SLEEP * (2 + 3 * attempt))
        d += timedelta(days=1)
    return sorted(set(files))


def download(db, bf, start: date, end: date, errors: Counter | None = None) -> int:
    _ensure(db)
    errors = Counter() if errors is None else errors
    have_ip = {m for (m,) in db.execute("SELECT market_id FROM bf_ip")}
    mo_ids = {m for (m,) in db.execute("SELECT market_id FROM bf_mo")}
    # done = processed before AND (in-play already kept, or nothing to keep: not a match-odds row we store)
    done = {p for (p,) in db.execute("SELECT path FROM bf_mo_files") if _mid(p) in have_ip or _mid(p) not in mo_ids}
    tmp = tempfile.mkdtemp(prefix="bffb")
    n = 0
    m = date(start.year, start.month, 1)
    while m <= end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        last = min(end, nxt - timedelta(days=1))
        files = _file_list_daily(bf, m, last, errors)
        todo = [f for f in files if f not in done]
        log.info("bffb %s: %d files (%d new)", m.strftime("%Y-%m"), len(files), len(todo))
        batch, paths, ips = [], [], []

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
                    row = parse(fh)
                    return row, parse.last_ip
            finally:
                os.remove(local)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(fetch, p): p for p in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                path = futs[fut]
                try:
                    row, ip = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors["download: " + str(e)[:120]] += 1
                    continue
                if row:
                    batch.append(row)
                if ip:
                    ips.append(ip)
                paths.append((path,))
                n += 1
                if i % 500 == 0:
                    _flush(db, batch, paths, ips)
                    batch, paths, ips = [], [], []
                    log.info("bffb %s: %d/%d", m.strftime("%Y-%m"), i, len(todo))
                    bf.keep_alive()
        _flush(db, batch, paths, ips)
        m = nxt
    return n


def _flush(db, batch, paths, ips=()):
    db.executemany("INSERT OR REPLACE INTO bf_mo VALUES (" + ",".join("?" * 17) + ")", batch)
    db.executemany("INSERT OR REPLACE INTO bf_ip VALUES (?,?,?,?)", ips)
    db.executemany("INSERT OR IGNORE INTO bf_mo_files VALUES (?)", paths)
    db.commit()


def _mid(path: str) -> str:
    """Market id from a historic file path ('.../1.123456789.bz2')."""
    return path.rsplit("/", 1)[-1].replace(".bz2", "")


def inplay(db, market_id: str):
    """[[home, draw, away], ...] per minute from kick-off, or None."""
    r = db.execute("SELECT path FROM bf_ip WHERE market_id=?", (market_id,)).fetchone()
    return json.loads(zlib.decompress(r[0])) if r and r[0] else None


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
        cc = COUNTRY.get(div)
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
    cc = COUNTRY.get(div)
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
