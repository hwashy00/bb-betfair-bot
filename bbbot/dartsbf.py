"""Betfair historic BASIC (free) DARTS -> darts.sqlite (never history.sqlite). Pre-match prices only.

Darts sits inside Betfair's 'Other Sports' files (sport name 'Darts' is rejected) with esports, rugby, MMA etc.,
and there is no darts filter, so:
  pass 1 (MATCH_ODDS): list every Other Sports MATCH_ODDS file day by day, open each one, keep the darts ones
          (eventTypeId 3503). Every file read is remembered (darts or not) so the job resumes where it stopped.
  pass 2 (--extra): HANDICAP / COMBINED_TOTAL / MOST_180S / player-average files - the file path carries the event
          id (/BASIC/2026/Nov/4/<eventId>/<marketId>.bz2), so only files of darts events found in pass 1 are fetched.

Prices kept per runner (last traded price, BASIC has no volumes):
  open  - first trade in the file          (+ when it happened)
  am10  - last trade by 10:00 UK on the day the match was played
  pre   - last trade before the market turned in-play (start times are placeholders: a whole Grand Slam
          session is listed at 13:00, so a fixed minutes-before-start snapshot means nothing)
  ticks - number of pre-match price changes (a rough "how busy" figure)
  won   - 1 winner, 0 loser, -1 withdrawn (REMOVED)
In-play: for match odds, the last traded price in every minute after the off is kept too (table dbf_ip) - one
price a minute, no score, so it can only test price paths (does a favourite who drifts to 3.0 in-play win more
than 1 in 3?), not "wrong given the score".
Team events (World Cup of Darts: 'South Africa v New Zealand', pairs 'A & B') are flagged team=1, not dropped."""
from __future__ import annotations

import bz2
import json
import logging
import os
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
DARTS = 3503
SPORT = "Other Sports"
WORKERS = 3
RETRY_WAIT = 3.0
SLEEP = 1.0
EXTRA_TYPES = ("HANDICAP", "COMBINED_TOTAL", "MOST_180S", "PLAYER_AVERAGE_A", "PLAYER_AVERAGE_B")
COUNTRIES = {"england", "scotland", "wales", "northern ireland", "ireland", "netherlands", "germany", "belgium",
             "austria", "poland", "australia", "new zealand", "south africa", "japan", "singapore", "usa", "canada",
             "sweden", "denmark", "finland", "spain", "portugal", "italy", "czech republic", "hungary", "lithuania",
             "latvia", "philippines", "hong kong", "china", "india", "brazil", "switzerland", "gibraltar", "russia",
             "northern-ireland", "croatia", "greece", "malaysia", "france", "norway", "slovakia", "bahrain",
             "united states", "chinese taipei", "guyana", "argentina"}


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS dbf (market_id TEXT PRIMARY KEY, event_id TEXT, mtype TEXT, day TEXT,
                  sched TEXT, inplay_at TEXT, event TEXT, market TEXT, country TEXT, team INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dbf_run (market_id TEXT, sel INTEGER, name TEXT, hc REAL, won INTEGER,
                  open REAL, open_at TEXT, am10 REAL, pre REAL, pre_at TEXT, ticks INTEGER,
                  PRIMARY KEY (market_id, sel, hc))""")
    db.execute("CREATE INDEX IF NOT EXISTS dbf_day ON dbf (day)")
    db.execute("CREATE INDEX IF NOT EXISTS dbf_event ON dbf (event_id)")
    # in-play price path (match odds): minute after the market turned in-play -> last traded price in that minute
    db.execute("CREATE TABLE IF NOT EXISTS dbf_ip (market_id TEXT, sel INTEGER, minute INTEGER, ltp REAL,"
               " PRIMARY KEY (market_id, sel, minute))")
    db.execute("CREATE TABLE IF NOT EXISTS dbf_files (path TEXT PRIMARY KEY, darts INTEGER)")
    db.commit()


def event_of(path: str) -> str | None:
    """/xds_nfs/edp_processed/BASIC/2026/Nov/4/36265813/1.264875632.bz2 -> '36265813'."""
    parts = path.rstrip("/").split("/")
    return parts[-2] if len(parts) >= 2 and parts[-2].isdigit() else None


def is_team(names) -> bool:
    return any("&" in n or "/" in n or n.strip().lower() in COUNTRIES for n in names)


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, UK).isoformat(timespec="minutes") if ms else None


def parse(lines) -> tuple | None:
    """One stream file -> (market row, runner rows), or None if it isn't darts. Pre-match trades only."""
    defn, first_defn, mid, ticks, inplay_at = {}, None, None, {}, None
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            d = mc.get("marketDefinition")
            if d:
                if first_defn is None:
                    first_defn = d
                    if int(d.get("eventTypeId") or 0) != DARTS:
                        return None  # not darts: stop reading the file
                if d.get("inPlay") and inplay_at is None and pt:
                    inplay_at = pt
                defn = d
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks.setdefault((rc["id"], rc.get("hc", 0) or 0), []).append((pt, rc["ltp"]))
    if not defn or not mid:
        return None
    try:
        sched = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    played = datetime.fromtimestamp(inplay_at / 1000, UK) if inplay_at else sched.astimezone(UK)
    am10 = datetime(played.year, played.month, played.day, 10, 0, tzinfo=UK).timestamp() * 1000
    cutoff = inplay_at or sched.timestamp() * 1000
    runners = defn.get("runners") or []
    names = [(r.get("name") or "").strip() for r in runners]
    market = (mid, str(defn.get("eventId") or ""), defn.get("marketType") or "", played.date().isoformat(),
              sched.astimezone(UK).isoformat(timespec="minutes"), _iso(inplay_at), defn.get("eventName") or "",
              defn.get("name") or "", defn.get("countryCode") or "", int(is_team(names)))
    rows = []
    for r, name in zip(runners, names):
        hc = float(r.get("hc") or 0)
        tk = [x for x in ticks.get((r.get("id"), r.get("hc", 0) or 0), []) if x[0] < cutoff]
        if not tk and hc == 0:
            tk = [x for (sid, _), v in ticks.items() if sid == r.get("id") for x in v if x[0] < cutoff]
        tk.sort()
        by10 = [p for t, p in tk if t <= am10]
        won = -1 if r.get("status") == "REMOVED" else int(r.get("status") == "WINNER")  # -1 = withdrawn
        rows.append((mid, r.get("id"), name, hc, won,
                     tk[0][1] if tk else None, _iso(tk[0][0]) if tk else None, by10[-1] if by10 else None,
                     tk[-1][1] if tk else None, _iso(tk[-1][0]) if tk else None, len(tk)))
    ip = []
    if inplay_at and market[2] == "MATCH_ODDS":  # in-play path: last traded price in each minute after the off
        for (sel, hc), tk in ticks.items():
            last = {}
            for t, p in sorted(tk):
                if t >= inplay_at:
                    last[int((t - inplay_at) // 60000)] = p
            ip += [(mid, sel, m, p) for m, p in sorted(last.items())]
    return market, rows, ip


def _list_day(bf, d: date, mtypes, errors: Counter) -> list[str]:
    """mtypes None = every market type (used to find all the darts side markets of known darts events)."""
    for attempt in range(3):
        try:
            return bf.client.historic.get_file_list(
                SPORT, "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month), str(d.year),
                market_types_collection=list(mtypes) if mtypes else None, file_type_collection=["M"])
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                errors["day list: " + str(e)[:160]] += 1
            time.sleep(SLEEP * (2 + 3 * attempt))
    return []


def download(db, bf, start: date, end: date, extra: bool = False, errors: Counter | None = None,
             all_types: bool = False) -> int:
    """Day by day, resumable. extra=False: MATCH_ODDS (finds the darts events). extra=True: the other darts
    markets, only for events already known to be darts."""
    ensure(db)
    errors = Counter() if errors is None else errors
    done = {p for (p,) in db.execute("SELECT path FROM dbf_files")}
    events = {e for (e,) in db.execute("SELECT DISTINCT event_id FROM dbf")} if extra else None
    mtypes = (None if all_types else EXTRA_TYPES) if extra else ("MATCH_ODDS",)
    tmp = tempfile.mkdtemp(prefix="dartsbf")
    n, d, t0 = 0, start, time.time()

    def fetch(path):
        """Download + parse. A file that isn't bz2 is usually Betfair answering with an error page (throttled):
        wait and fetch again, up to 4 tries. Plain-JSON files are read as they are."""
        last = ""
        for attempt in range(4):
            try:
                local = bf.client.historic.download_file(path, store_directory=tmp)
            except Exception as e:  # noqa: BLE001
                last = f"fetch {str(e)[:100]}"
                time.sleep(RETRY_WAIT * (attempt + 1))
                continue
            try:
                with open(local, "rb") as fh:
                    head = fh.read(3)
                if head == b"BZh":
                    with bz2.open(local, "rt") as fh:
                        return parse(fh)
                if head[:1] == b"{":
                    with open(local, "rt") as fh:
                        return parse(fh)
                with open(local, "rb") as fh:
                    last = "not bz2: " + fh.read(80).decode("utf-8", "replace").replace("\n", " ")
            finally:
                os.remove(local)
            time.sleep(RETRY_WAIT * (attempt + 1))
        raise RuntimeError(last)

    while d <= end:
        files = [f for f in _list_day(bf, d, mtypes, errors) if f not in done]
        if extra:
            files = [f for f in files if event_of(f) in events]
        mk, rr, ips, paths = [], [], [], []
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(fetch, p): p for p in files}
            for fut in as_completed(futs):
                try:
                    res = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors["download: " + str(e)[:120]] += 1
                    continue
                if res:
                    mk.append(res[0])
                    rr += res[1]
                    ips += res[2]
                paths.append((futs[fut], int(res is not None)))
                n += 1
        db.executemany("INSERT OR REPLACE INTO dbf VALUES (" + ",".join("?" * 10) + ")", mk)
        db.executemany("INSERT OR REPLACE INTO dbf_run VALUES (" + ",".join("?" * 11) + ")", rr)
        db.executemany("INSERT OR REPLACE INTO dbf_ip VALUES (?, ?, ?, ?)", ips)
        db.executemany("INSERT OR IGNORE INTO dbf_files VALUES (?, ?)", paths)
        db.commit()
        if d.day == 1 or d == end:
            log.info("dartsbf %s %s: %d files so far, %d darts markets, %.0f min", "extra" if extra else "odds",
                     d, n, db.execute("SELECT COUNT(*) FROM dbf").fetchone()[0], (time.time() - t0) / 60)
            bf.keep_alive()
        d += timedelta(days=1)
    return n


def summary(db) -> str:
    ensure(db)
    out = ["DARTS BETFAIR (darts.sqlite)"]
    names = db.execute("""SELECT mtype, COUNT(*), MIN(market), MAX(market) FROM dbf WHERE mtype != 'MATCH_ODDS'
                          GROUP BY 1 ORDER BY 2 DESC LIMIT 25""").fetchall()
    for mtype, c, teams in db.execute("SELECT mtype, COUNT(*), SUM(team) FROM dbf GROUP BY 1 ORDER BY 2 DESC"):
        out.append(f"  {mtype}: {c} markets ({teams or 0} team/pairs)")
    yrs = db.execute("SELECT substr(day,1,4), COUNT(*), SUM(inplay_at IS NOT NULL) FROM dbf "
                     "WHERE mtype='MATCH_ODDS' AND team=0 GROUP BY 1 ORDER BY 1").fetchall()
    out.append("  singles match odds per year (went in-play): "
               + " ".join(f"{y}:{c}({ip})" for y, c, ip in yrs))
    row = db.execute("""SELECT COUNT(*), SUM(r.pre IS NOT NULL), AVG(r.ticks) FROM dbf_run r JOIN dbf m USING (market_id)
                        WHERE m.mtype='MATCH_ODDS' AND m.team=0""").fetchone()
    if row and row[0]:
        out.append(f"  runners {row[0]}, with a pre-play price {row[1]}, avg price changes {row[2]:.0f}")
    rem = db.execute("SELECT COUNT(*) FROM dbf_run WHERE won = -1").fetchone()[0]
    out.append(f"  withdrawn runners (won=-1): {rem}")
    rc = db.execute("""SELECT n, COUNT(*) FROM (SELECT m.market_id, COUNT(r.sel) n FROM dbf m
                       LEFT JOIN dbf_run r USING (market_id) WHERE m.mtype='MATCH_ODDS' GROUP BY 1) GROUP BY 1""").fetchall()
    out.append("  match odds markets by runners stored: " + " ".join(f"{n}:{c}" for n, c in rc))
    odd = db.execute("""SELECT m.event, m.market, m.inplay_at IS NOT NULL, GROUP_CONCAT(r.name, ' | ') FROM dbf m
                        LEFT JOIN dbf_run r USING (market_id) WHERE m.mtype='MATCH_ODDS' GROUP BY m.market_id
                        HAVING COUNT(r.sel) != 2 LIMIT 5""").fetchall()
    out += [f"    e.g. {e!r} / {mk!r} in-play:{ip} runners: {rn}" for e, mk, ip, rn in odd]
    ipn = db.execute("SELECT COUNT(DISTINCT market_id), COUNT(*) FROM dbf_ip").fetchone()
    out.append(f"  in-play paths: {ipn[0]} markets, {ipn[1]} minute prices")
    if names:
        out.append("  side markets (type: count · example market names):")
        out += [f"    {t}: {c} · e.g. {a!r} / {b!r}" for t, c, a, b in names]
    files = db.execute("SELECT COUNT(*), SUM(darts) FROM dbf_files").fetchone()
    out.append(f"  files read {files[0]}, darts {files[1] or 0}")
    return "\n".join(out)
