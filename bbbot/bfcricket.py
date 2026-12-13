"""Betfair historic (BASIC, free) CRICKET MATCH_ODDS -> cricket.sqlite, linked to Cricsheet matches.

BASIC = last traded price once a minute, no volumes. Per market we keep, for each runner (2, or 3 with The Draw):
  open - first trade we see       d24 - last trade 24h before the scheduled start
  e3   - last trade 3h before      pre - last trade before the market turned in-play
plus the number of pre-match price changes (a rough liquidity figure) and Betfair's winner. In-play we keep a
per-minute LTP path for both teams (JSON: [[minute since in-play, p1, p2], ...]) so in-play ideas (e.g. the chase
price at the innings break) can be tested later without downloading again.
Cricket BASIC must be added (free) on historicdata.betfair.com first, like Tennis / Soccer."""
from __future__ import annotations

import bz2
import json
import logging
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger(__name__)
SPORT = "Cricket"
PLAN = "Basic Plan"
SLEEP = 1.0
WORKERS = 4
NCOL = 22


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS cbf (market_id TEXT PRIMARY KEY, day TEXT, start TEXT, event TEXT,
                  country TEXT, nrun INTEGER, r1 TEXT, r2 TEXT, winner INTEGER, o1 REAL, o2 REAL, d1 REAL, d2 REAL,
                  e1 REAL, e2 REAL, pre1 REAL, pre2 REAL, pre3 REAL, ticks INTEGER, ip_at TEXT, ip TEXT,
                  draw_won INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS cbf_day ON cbf (day)")
    db.execute("CREATE TABLE IF NOT EXISTS cbf_files (path TEXT PRIMARY KEY)")
    # overs-runs LINE markets: inn/ovr from the market type (2_INNING_10_OVR_LINE -> 2, 10; whole innings -> 0)
    db.execute("""CREATE TABLE IF NOT EXISTS cbl (market_id TEXT PRIMARY KEY, day TEXT, start TEXT, event TEXT,
                  mtype TEXT, inn INTEGER, ovr INTEGER, line_open REAL, line_pre REAL, ticks INTEGER, ip_at TEXT,
                  ip TEXT, closed INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS cbl_ev ON cbl (day, event)")
    db.execute("CREATE TABLE IF NOT EXISTS cbl_files (path TEXT PRIMARY KEY)")
    # Betfair market -> Cricsheet match. flip=1: Betfair runner 1 is Cricsheet team2. ok=1: same winner.
    db.execute("""CREATE TABLE IF NOT EXISTS cbf_link (market_id TEXT PRIMARY KEY, match_id TEXT, flip INTEGER,
                  ok INTEGER)""")
    db.commit()


def parse(lines) -> tuple | None:
    """One MATCH_ODDS stream file -> one cbf row, or None."""
    defn, mid, ticks, inplay_at = {}, None, {}, None
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            d = mc.get("marketDefinition")
            if d:
                if d.get("inPlay") and inplay_at is None and pt:
                    inplay_at = pt
                defn = d
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks.setdefault(rc["id"], []).append((pt, rc["ltp"]))
    if not defn or defn.get("marketType") != "MATCH_ODDS" or not mid:
        return None
    runners = sorted(defn.get("runners") or [], key=lambda r: r.get("sortPriority", 9))
    draw = [r for r in runners if (r.get("name") or "").strip().lower() in ("the draw", "draw", "tie")]
    teams = [r for r in runners if r not in draw]
    if len(teams) != 2 or len(draw) > 1:
        return None
    try:
        start = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    start_ms = start.timestamp() * 1000
    cutoff = inplay_at if inplay_at is not None else start_ms

    def last(r, upto):
        s = [p for (t, p) in ticks.get(r.get("id"), []) if t <= upto]
        return s[-1] if s else None

    def first(r):
        s = [p for (t, p) in ticks.get(r.get("id"), []) if t <= cutoff]
        return s[0] if s else None

    a, b = teams
    win = next((i for i, r in enumerate(teams) if r.get("status") == "WINNER"), None)
    draw_won = int(bool(draw) and draw[0].get("status") == "WINNER")
    n = sum(1 for r in teams for (t, _) in ticks.get(r.get("id"), []) if t <= cutoff)
    ip = []
    if inplay_at is not None:
        per_min: dict[int, list] = {}
        for k, r in enumerate(teams):
            for t, p in ticks.get(r.get("id"), []):
                if t > inplay_at:
                    per_min.setdefault(int((t - inplay_at) // 60000), [None, None])[k] = p
        ip = [[m, *v] for m, v in sorted(per_min.items())]
    d24, e3 = start_ms - 24 * 3600e3, start_ms - 3 * 3600e3
    return (mid, start.date().isoformat(), start.isoformat(), defn.get("eventName") or "",
            defn.get("countryCode") or "", len(runners), (a.get("name") or "").strip(), (b.get("name") or "").strip(),
            win, first(a), first(b), last(a, min(d24, cutoff)), last(b, min(d24, cutoff)),
            last(a, min(e3, cutoff)), last(b, min(e3, cutoff)), last(a, cutoff), last(b, cutoff),
            last(draw[0], cutoff) if draw else None, n,
            datetime.fromtimestamp(inplay_at / 1000, tz=timezone.utc).isoformat() if inplay_at else None,
            json.dumps(ip, separators=(",", ":")) if ip else None, draw_won)


LCOL = 13
LINE_RE = re.compile(r"^(\d)_INNINGS?_(?:(\d+)_OVR_LINE|RUNS_LINE)$")
LINE_TYPES = tuple(f"{i}_INNING_{o}_OVR_LINE" for i in (1, 2) for o in (3, 4, 6, 8, 10, 12, 15, 18, 20, 30, 40, 50)) \
    + ("1_INNINGS_RUNS_LINE", "2_INNINGS_RUNS_LINE")


def parse_line(lines) -> tuple | None:
    """One overs-runs LINE market -> cbl row. In Betfair line markets the traded 'price' IS the runs line (bets
    are matched at evens), so LTP = the line. We keep the first line, the last line before the off, and the
    in-play path per minute (JSON [[minute, line], ...]) for lines that are only bet once the match is on."""
    defn, mid, ticks, inplay_at = {}, None, [], None
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            d = mc.get("marketDefinition")
            if d:
                if d.get("inPlay") and inplay_at is None and pt:
                    inplay_at = pt
                defn = d
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks.append((pt, rc["ltp"]))
    mt = defn.get("marketType") or ""
    m = LINE_RE.match(mt)
    if not m or not mid:
        return None
    try:
        start = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    cutoff = inplay_at if inplay_at is not None else start.timestamp() * 1000
    pre = [p for t, p in ticks if t <= cutoff]
    ip = {}
    if inplay_at is not None:
        for t, p in ticks:
            if t > inplay_at:
                ip[int((t - inplay_at) // 60000)] = p
    return (mid, start.date().isoformat(), start.isoformat(), defn.get("eventName") or "", mt, int(m.group(1)),
            int(m.group(2) or 0), pre[0] if pre else None, pre[-1] if pre else None, len(pre),
            datetime.fromtimestamp(inplay_at / 1000, tz=timezone.utc).isoformat() if inplay_at else None,
            json.dumps([[k, v] for k, v in sorted(ip.items())], separators=(",", ":")) if ip else None,
            int(defn.get("status") == "CLOSED"))


def purchased(bf) -> str | None:
    try:
        mine = bf.client.historic.get_my_data()
    except Exception:  # noqa: BLE001
        return None
    have = [x for x in mine or [] if str(x.get("sport", "")).lower() == "cricket"
            and "basic" in str(x.get("plan", "")).lower()]
    if not have:
        return ("⚠ Cricket BASIC is not on your Betfair historic data account - add it (free) on "
                "historicdata.betfair.com: Cricket, Basic plan, 2016 to now. Downloads will fail until then.")
    return None


def _opts(bf, a: date, b: date, market_types=None):
    kw = {"file_type_collection": ["M"]}
    if market_types:
        kw["market_types_collection"] = market_types
    return bf.client.historic.get_collection_options(
        SPORT, PLAN, str(a.day), str(a.month), str(a.year), str(b.day), str(b.month), str(b.year), **kw)


def market_types(bf, start: date, end: date) -> str:
    """What cricket markets Betfair has files for (counts), so we know what else could be tested."""
    try:
        opts = _opts(bf, start, end)
    except Exception as e:  # noqa: BLE001
        return f"collection options failed: {str(e)[:200]}"
    mts = sorted(opts.get("marketTypesCollection") or [], key=lambda x: -x.get("count", 0))
    cs = sorted(opts.get("countriesCollection") or [], key=lambda x: -x.get("count", 0))
    return (f"Cricket market types with files {start} to {end}:\n"
            + "\n".join(f"  {m.get('name')}: {m.get('count')}" for m in mts[:40])
            + "\ncountries: " + ", ".join(f"{c.get('name')}:{c.get('count')}" for c in cs[:25]))


def _countries(bf, a, b, errors, mtypes=("MATCH_ODDS",)):
    for attempt in range(3):
        try:
            opts = _opts(bf, a, b, list(mtypes))
            return sorted({c["name"] for c in opts.get("countriesCollection") or [] if c.get("name")})
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                errors["countries: " + str(e)[:160]] += 1
            time.sleep(SLEEP * (2 + 3 * attempt))
    return []


def _file_list_daily(bf, a, b, countries, errors, mtypes=("MATCH_ODDS",)):
    files, d = [], a
    while d <= b:
        for attempt in range(3):
            try:
                files += bf.client.historic.get_file_list(
                    SPORT, PLAN, str(d.day), str(d.month), str(d.year), str(d.day), str(d.month), str(d.year),
                    market_types_collection=list(mtypes), countries_collection=countries,
                    file_type_collection=["M"])
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    errors["day list: " + str(e)[:160]] += 1
                time.sleep(SLEEP * (2 + 3 * attempt))
        d += timedelta(days=1)
    return sorted(set(files))


def download(db, bf, start: date, end: date, errors: Counter | None = None, mtypes=("MATCH_ODDS",),
             parser=None, table: str = "cbf") -> int:
    """Resumable month-by-month download. Default = match odds into cbf; lines: mtypes=LINE_TYPES,
    parser=parse_line, table='cbl'."""
    ensure(db)
    parser = parser or parse
    errors = Counter() if errors is None else errors
    done = {p for (p,) in db.execute(f"SELECT path FROM {table}_files")}
    tmp = tempfile.mkdtemp(prefix="bfc")
    n = 0
    m = date(start.year, start.month, 1)
    while m <= end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        a, b = max(m, start), min(end, nxt - timedelta(days=1))
        countries = _countries(bf, a, b, errors, mtypes)
        files = _file_list_daily(bf, a, b, countries, errors, mtypes) if countries else []
        todo = [f for f in files if f not in done]
        log.info("bfcricket %s: %d countries, %d files (%d new)", m.strftime("%Y-%m"), len(countries), len(files),
                 len(todo))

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
                    return parser(fh)
            finally:
                os.remove(local)

        batch, paths = [], []
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(fetch, p): p for p in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                try:
                    row = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors["download: " + str(e)[:120]] += 1
                    continue
                if row:
                    batch.append(row)
                paths.append((futs[fut],))
                n += 1
                if i % 300 == 0:
                    _flush(db, batch, paths, table)
                    batch, paths = [], []
                    log.info("bfcricket %s: %d/%d", m.strftime("%Y-%m"), i, len(todo))
                    bf.keep_alive()
        _flush(db, batch, paths, table)
        m = nxt
    return n


def _flush(db, batch, paths, table="cbf"):
    n = NCOL if table == "cbf" else LCOL
    db.executemany(f"INSERT OR REPLACE INTO {table} VALUES (" + ",".join("?" * n) + ")", batch)
    db.executemany(f"INSERT OR IGNORE INTO {table}_files VALUES (?)", paths)
    db.commit()


# ---- linking Betfair markets to Cricsheet matches ----
DROP = {"women", "w", "cc", "ccc", "cricket", "club", "xi", "t20", "the", "fc"}
FEMALE = re.compile(r"\b(women|womens|w)\b", re.I)


def gender(name: str) -> str:
    return "female" if FEMALE.search(name or "") else "male"


def tokens(name: str) -> frozenset:
    s = re.sub(r"\(.*?\)", " ", (name or "").lower())
    return frozenset(t for t in re.sub(r"[^a-z]+", " ", s).split() if t not in DROP)


def sim(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _score(bf_a, bf_b, cs_a, cs_b) -> float:
    s1, s2 = sim(bf_a, cs_a), sim(bf_b, cs_b)
    lo, hi = min(s1, s2), max(s1, s2)
    return lo + hi if (lo >= 0.5 or (hi == 1.0 and lo >= 0.3)) else 0.0


def link(db) -> str:
    ensure(db)
    by_day = defaultdict(list)
    for mid, day, g, t1, t2, win in db.execute("SELECT match_id, day, gender, team1, team2, winner FROM cm"):
        by_day[day].append((mid, g, tokens(t1), tokens(t2), t1, t2, win))
    rows, per = [], Counter()
    total = disagree = 0
    for mkt, day, r1, r2, w in db.execute("SELECT market_id, day, r1, r2, winner FROM cbf"):
        total += 1
        g = "female" if (gender(r1) == "female" or gender(r2) == "female") else "male"
        a, b = tokens(r1), tokens(r2)
        d0 = date.fromisoformat(day)
        best = None
        for off in (0, -1, 1):
            for mid, cg, c1, c2, t1, t2, win in by_day.get((d0 + timedelta(days=off)).isoformat(), []):
                if cg != g:
                    continue
                for flip, (x, y) in ((0, (c1, c2)), (1, (c2, c1))):
                    sc = _score(a, b, x, y) - 0.01 * abs(off)
                    if sc > 0 and (best is None or sc > best[0]):
                        best = (sc, mid, flip, t1, t2, win)
        if not best:
            continue
        _, mid, flip, t1, t2, win = best
        cs_win_idx = None if win is None else (0 if win == t1 else 1 if win == t2 else None)
        bf_idx = None if w is None else (w ^ flip)  # Betfair winner expressed as Cricsheet team index
        ok = int(cs_win_idx is not None and bf_idx == cs_win_idx)
        disagree += cs_win_idx is not None and bf_idx is not None and bf_idx != cs_win_idx
        rows.append((mkt, mid, flip, ok))
        per[day[:4]] += 1
    db.execute("DELETE FROM cbf_link")
    db.executemany("INSERT OR REPLACE INTO cbf_link VALUES (?,?,?,?)", rows)
    db.commit()
    comp = db.execute("""SELECT cm.comp, COUNT(*) FROM cbf_link l JOIN cm ON cm.match_id=l.match_id
                         WHERE cm.mtype IN ('T20','IT20') GROUP BY 1 ORDER BY 2 DESC LIMIT 20""").fetchall()
    return (f"Betfair cricket: linked {len(rows)}/{total} markets to Cricsheet ({len(rows) / max(total, 1):.0%}); "
            f"winner differs on {disagree}\nper year: " + " ".join(f"{y[2:]}:{c}" for y, c in sorted(per.items()))
            + "\nT20 linked by comp:\n" + "\n".join(f"  {c}: {k}" for c, k in comp))
