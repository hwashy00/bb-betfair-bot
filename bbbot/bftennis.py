"""Betfair historic (BASIC, free) TENNIS MATCH_ODDS -> tennis.sqlite, linked to tennis-data matches. Pre-match only.

Per market (singles only) we keep, for both players, the exchange last-traded price
  early - 2 hours before the scheduled start (marketTime)
  pre   - the last trade before the market turned in-play (tennis start times drift: "followed by" on the order of
          play, so a fixed minutes-before-start snapshot is often hours early)
plus the number of pre-match price changes (a rough "how busy was this market" figure - BASIC files have no volumes)
and Betfair's winner. Betfair settles a retirement on the player who goes through; a walkover is void (no winner),
so those rows carry no Betfair result and are skipped at Betfair prices.

Files are listed day by day (month lists came back silently incomplete for football) with NO country filter: from
2024 most tennis markets carry a blank country, which a country list silently dropped. Resumable: finished files are remembered.
The Tennis BASIC data must be added (free) on historicdata.betfair.com first - like Soccer."""
from __future__ import annotations

import bz2
import json
import logging
import os
import tempfile
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger(__name__)
SLEEP = 1.0
WORKERS = 4
EARLY_H = 2


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS tbf (market_id TEXT PRIMARY KEY, day TEXT, start TEXT, event TEXT,
                  p1 TEXT, p2 TEXT, country TEXT, winner INTEGER, e1 REAL, e2 REAL, pre1 REAL, pre2 REAL,
                  ticks INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS tbf_day ON tbf (day)")
    db.execute("CREATE TABLE IF NOT EXISTS tbf_files (path TEXT PRIMARY KEY)")
    # in-play price path of a MATCH_ODDS market (--inplay): zlib JSON [[minute since in-play, ltp p1, ltp p2], ...]
    # one entry per minute in which a price changed (carry the last one forward)
    db.execute("CREATE TABLE IF NOT EXISTS tbf_ip (market_id TEXT PRIMARY KEY, inplay_at TEXT, path BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS tbf_files_ip (path TEXT PRIMARY KEY)")
    # any other tennis market type (--type=COMBINED_TOTAL,HANDICAP...), kept whole so its layout can be decoded later:
    # defn = trimmed market definition (bettingType, line fields, runners with handicap + final status),
    # early / pre = {"runnerId|handicap": ltp} 2 h before the scheduled start / last before in-play
    db.execute("""CREATE TABLE IF NOT EXISTS tbf_mkt (market_id TEXT PRIMARY KEY, mtype TEXT, day TEXT, start TEXT,
                  event TEXT, betting_type TEXT, defn TEXT, early TEXT, pre TEXT, ticks INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS tbf_mkt_ev ON tbf_mkt (mtype, day)")
    db.execute("CREATE TABLE IF NOT EXISTS tbf_mkt_files (path TEXT PRIMARY KEY)")
    # tennis-data match -> Betfair prices for ITS winner (w) and loser (l); bf_ok = Betfair settled the same winner
    db.execute("""CREATE TABLE IF NOT EXISTS tbf_link (tour TEXT, mdate TEXT, winner TEXT, loser TEXT,
                  market_id TEXT, ew REAL, el REAL, prew REAL, prel REAL, ticks INTEGER, bf_ok INTEGER,
                  PRIMARY KEY (tour, mdate, winner, loser))""")
    db.commit()


def parse(lines) -> tuple | None:
    """One MATCH_ODDS stream file -> one tbf row, or None (not singles match odds)."""
    return parse_full(lines)[0]


def parse_full(lines, keep_ip: bool = False):
    """-> (tbf row or None, tbf_ip row or None). keep_ip keeps the per-minute in-play price path."""
    defn, mid, ticks = {}, None, {}
    ip = {}
    inplay_at = None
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
                    if inplay_at is None:
                        ticks.setdefault(rc["id"], []).append((pt, rc["ltp"]))
                    elif keep_ip:
                        ip.setdefault(rc["id"], []).append((pt, rc["ltp"]))
    if not defn or defn.get("marketType") != "MATCH_ODDS" or not mid:
        return None, None
    runners = sorted(defn.get("runners") or [], key=lambda r: r.get("sortPriority", 9))
    if len(runners) != 2:
        return None, None
    names = [(r.get("name") or "").strip() for r in runners]
    if not all(names) or any("/" in n for n in names):  # doubles
        return None, None
    try:
        start = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None, None
    start_ms = start.timestamp() * 1000
    cutoff = inplay_at if inplay_at is not None else start_ms  # never in-play: only trust trades before the start
    early_ms = start_ms - EARLY_H * 3600 * 1000

    def last(i, upto):
        s = [p for (t, p) in ticks.get(runners[i].get("id"), []) if t <= upto]
        return s[-1] if s else None

    winner = next((i for i, r in enumerate(runners) if r.get("status") == "WINNER"), None)
    n = sum(1 for i in (0, 1) for (t, _) in ticks.get(runners[i].get("id"), []) if t <= cutoff)
    row = (mid, start.date().isoformat(), start.isoformat(), defn.get("eventName") or "", names[0], names[1],
           defn.get("countryCode") or "", winner, last(0, min(early_ms, cutoff)), last(1, min(early_ms, cutoff)),
           last(0, cutoff), last(1, cutoff), n)
    ipr = None
    if keep_ip and inplay_at is not None:
        ipr = (mid, datetime.fromtimestamp(inplay_at / 1000, tz=timezone.utc).isoformat(),
               zlib.compress(json.dumps(ip_path(ip, runners, inplay_at, row[10], row[11])).encode()))
    return row, ipr


def ip_path(ip: dict, runners, inplay_at, pre1, pre2) -> list:
    """Per-minute in-play path [[minute, ltp1, ltp2], ...]: last price in each minute, carried forward, one entry per
    minute in which either price changed (starts from the pre-off prices)."""
    ev = sorted([(t, 0, p) for t, p in ip.get(runners[0].get("id"), [])] +
                [(t, 1, p) for t, p in ip.get(runners[1].get("id"), [])])
    cur = [pre1, pre2]
    out, last_m, last_row = [], None, None
    for t, i, p in ev:
        mnt = int((t - inplay_at) // 60000)
        if last_m is not None and mnt != last_m and last_row != cur:
            out.append([last_m, cur[0], cur[1]])
            last_row = list(cur)
        cur[i] = p
        last_m = mnt
    if last_m is not None and last_row != cur:
        out.append([last_m, cur[0], cur[1]])
    return out


def parse_any(lines, mtype: str) -> tuple | None:
    """Any other market type -> one tbf_mkt row (kept whole: the layout of line/handicap markets is decoded later)."""
    defn, mid, ticks = {}, None, defaultdict(list)
    inplay_at = None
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
            if inplay_at is not None:
                continue
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks[f"{rc.get('id')}|{rc.get('hc', 0)}"].append((pt, rc["ltp"]))
    if not defn or not mid or defn.get("marketType") != mtype:
        return None
    try:
        start = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    start_ms = start.timestamp() * 1000
    cutoff = inplay_at if inplay_at is not None else start_ms
    early_ms = min(start_ms - EARLY_H * 3600 * 1000, cutoff)

    def snap(upto):
        out = {}
        for k, v in ticks.items():
            s_ = [p for t, p in v if t <= upto]
            if s_:
                out[k] = s_[-1]
        return out
    keep = {k: defn.get(k) for k in ("bettingType", "lineMinUnit", "lineMaxUnit", "lineInterval", "priceLadderDefinition",
                                     "marketBaseRate", "eventName", "name", "numberOfWinners", "countryCode")
            if defn.get(k) is not None}
    keep["runners"] = [{k: r.get(k) for k in ("id", "name", "hc", "sortPriority", "status", "adjustmentFactor")
                        if r.get(k) is not None} for r in defn.get("runners") or []]
    n = sum(1 for v in ticks.values() for t, _ in v if t <= cutoff)
    return (mid, mtype, start.date().isoformat(), start.isoformat(), defn.get("eventName") or "",
            defn.get("bettingType") or "", json.dumps(keep), json.dumps(snap(early_ms)), json.dumps(snap(cutoff)), n)


def purchased(bf) -> str | None:
    """Warning text if Tennis BASIC isn't on the account's historic data list (None = looks fine / can't tell)."""
    try:
        mine = bf.client.historic.get_my_data()
    except Exception:  # noqa: BLE001
        return None
    have = [x for x in mine or [] if str(x.get("sport", "")).lower() == "tennis"
            and "basic" in str(x.get("plan", "")).lower()]
    if not have:
        return ("⚠ Tennis BASIC is not on your Betfair historic data account - add it (free) on "
                "historicdata.betfair.com: Tennis, Basic plan, 2016 to now. Downloads will fail until then.")
    return None


def _countries(bf, a: date, b: date, errors: Counter) -> list[str]:
    for attempt in range(3):
        try:
            opts = bf.client.historic.get_collection_options(
                "Tennis", "Basic Plan", str(a.day), str(a.month), str(a.year), str(b.day), str(b.month), str(b.year),
                market_types_collection=["MATCH_ODDS"], file_type_collection=["M"])
            return sorted({c["name"] for c in opts.get("countriesCollection") or [] if c.get("name")})
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                errors["countries: " + str(e)[:160]] += 1
            time.sleep(SLEEP * (2 + 3 * attempt))
    return []


def _file_list_daily(bf, a: date, b: date, errors: Counter, mtype: str = "MATCH_ODDS"):
    """No country filter: from 2024 most tennis markets have a BLANK country, and a country list (which can't name
    the blank one - Betfair answers 400) silently dropped ~60% of them (probe 12 Nov 2026: 41 of 103 files)."""
    files, d = [], a
    while d <= b:
        for attempt in range(3):
            try:
                files += bf.client.historic.get_file_list(
                    "Tennis", "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month),
                    str(d.year), market_types_collection=[mtype], file_type_collection=["M"])
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    errors["day list: " + str(e)[:160]] += 1
                time.sleep(SLEEP * (2 + 3 * attempt))
        d += timedelta(days=1)
    return sorted(set(files))


def download(db, bf, start: date, end: date, errors: Counter | None = None, mtype: str = "MATCH_ODDS",
             inplay: bool = False) -> int:
    """MATCH_ODDS pre-match (default) · MATCH_ODDS with in-play paths (inplay=True; also refills tbf) · any other
    market type kept whole (mtype=...). Each mode remembers its own finished files."""
    ensure(db)
    errors = Counter() if errors is None else errors
    mo = mtype == "MATCH_ODDS"
    done_t = ("tbf_files_ip" if inplay else "tbf_files") if mo else "tbf_mkt_files"
    done = {p for (p,) in db.execute(f"SELECT path FROM {done_t}")}
    tmp = tempfile.mkdtemp(prefix="bft")
    n = 0
    m = date(start.year, start.month, 1)
    while m <= end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        a, b = max(m, start), min(end, nxt - timedelta(days=1))
        files = _file_list_daily(bf, a, b, errors, mtype)
        todo = [f for f in files if f not in done]
        log.info("bftennis %s%s %s: %d files (%d new)", mtype, " +in-play" if inplay else "", m.strftime("%Y-%m"),
                 len(files), len(todo))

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
                    if not mo:
                        return parse_any(fh, mtype)
                    return parse_full(fh, keep_ip=inplay) if inplay else parse(fh)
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
                if i % 500 == 0:
                    _flush(db, batch, paths, mo, inplay)
                    batch, paths = [], []
                    log.info("bftennis %s %s: %d/%d", mtype, m.strftime("%Y-%m"), i, len(todo))
                    bf.keep_alive()
        _flush(db, batch, paths, mo, inplay)
        m = nxt
    return n


def _flush(db, batch, paths, mo=True, inplay=False):
    if not mo:
        db.executemany("INSERT OR REPLACE INTO tbf_mkt VALUES (" + ",".join("?" * 10) + ")", batch)
        db.executemany("INSERT OR IGNORE INTO tbf_mkt_files VALUES (?)", paths)
    elif inplay:
        db.executemany("INSERT OR REPLACE INTO tbf VALUES (" + ",".join("?" * 13) + ")", [r for r, _ in batch if r])
        db.executemany("INSERT OR REPLACE INTO tbf_ip VALUES (?,?,?)", [ip for _, ip in batch if ip])
        db.executemany("INSERT OR IGNORE INTO tbf_files_ip VALUES (?)", paths)
        db.executemany("INSERT OR IGNORE INTO tbf_files VALUES (?)", paths)
    else:
        db.executemany("INSERT OR REPLACE INTO tbf VALUES (" + ",".join("?" * 13) + ")", batch)
        db.executemany("INSERT OR IGNORE INTO tbf_files VALUES (?)", paths)
    db.commit()


def show(db, mtype: str, k: int = 3) -> str:
    """A few stored markets of one type, to see how Betfair lays it out (lines, runners, prices)."""
    ensure(db)
    n = db.execute("SELECT COUNT(*) FROM tbf_mkt WHERE mtype=?", (mtype,)).fetchone()[0]
    out = [f"{mtype}: {n} markets stored"]
    for r in db.execute("SELECT market_id, day, event, betting_type, defn, early, pre, ticks FROM tbf_mkt "
                        "WHERE mtype=? AND ticks > 5 ORDER BY day DESC LIMIT ?", (mtype, k)):
        out.append(f"--- {r[0]} {r[1]} {r[2]} · {r[3]} · {r[7]} pre-match price changes")
        out.append(f"defn: {r[4][:700]}")
        out.append(f"early: {r[5][:300]}")
        out.append(f"pre:   {r[6][:300]}")
    return "\n".join(out)


def link(db) -> str:
    """Pair tennis-data matches with Betfair markets: both players' surname + first initial, start within 2 days."""
    from .tennis import sk_keys, td_key
    ensure(db)
    idx = defaultdict(list)  # (key a, key b) -> [(day, row)]
    for r in db.execute("SELECT market_id, day, p1, p2, winner, e1, e2, pre1, pre2, ticks FROM tbf"):
        for k1 in sk_keys(r[2]):
            for k2 in sk_keys(r[3]):
                idx[(k1, k2)].append((date.fromisoformat(r[1]), r, 0))
                idx[(k2, k1)].append((date.fromisoformat(r[1]), r, 1))  # flipped: tennis-data winner is p2
    first = db.execute("SELECT MIN(day) FROM tbf").fetchone()[0]
    if not first:
        return "Betfair tennis: nothing downloaded yet"
    rows, total, disagree = [], 0, 0
    per_year = Counter()
    for tour, md, w, lo in db.execute("SELECT tour, mdate, winner, loser FROM todds WHERE mdate>=?", (first,)):
        total += 1
        kw, kl = td_key(w), td_key(lo)
        if kw == kl:
            continue
        d = date.fromisoformat(md)
        cands = [(abs((bd - d).days), r, flip) for bd, r, flip in idx.get((kw, kl), []) if abs((bd - d).days) <= 2]
        if not cands:
            continue
        _, r, flip = min(cands, key=lambda c: c[0])
        mid, _, _, _, bw, e1, e2, pre1, pre2, ticks = r
        wi = 1 if flip else 0  # index of the tennis-data winner among Betfair's runners
        ok = 1 if bw == wi else 0
        disagree += bw is not None and bw != wi
        ew, el = (e2, e1) if flip else (e1, e2)
        pw, pl = (pre2, pre1) if flip else (pre1, pre2)
        rows.append((tour, md, w, lo, mid, ew, el, pw, pl, ticks, ok))
        per_year[md[:4]] += 1
    db.execute("DELETE FROM tbf_link")
    db.executemany("INSERT OR REPLACE INTO tbf_link VALUES (" + ",".join("?" * 11) + ")", rows)
    db.commit()
    yrs = " ".join(f"{y[2:]}:{c}" for y, c in sorted(per_year.items()))
    return (f"Betfair tennis: linked {len(rows)}/{total} tennis-data matches since {first} "
            f"({len(rows) / max(total, 1):.0%}); Betfair winner differs on {disagree} (walkovers/voids excluded)\n"
            f"linked per year: {yrs}")


def market_types(bf, a: date, b: date) -> str:
    """Which tennis market types the free BASIC files hold (and how many) for a date span - nothing downloaded."""
    opts = bf.client.historic.get_collection_options(
        "Tennis", "Basic Plan", str(a.day), str(a.month), str(a.year), str(b.day), str(b.month), str(b.year))
    mt = sorted(opts.get("marketTypesCollection") or [], key=lambda x: -(x.get("count") or 0))
    lines = [f"Betfair BASIC tennis market types {a} to {b}:"]
    lines += [f"  {x.get('name')}: {x.get('count')}" for x in mt]
    return "\n".join(lines)


def probe_countries(bf, d: date) -> str:
    """One day's MATCH_ODDS file count three ways: our country list, no country filter, country list + blank."""
    errors = Counter()
    cs = _countries(bf, d, d, errors)
    out = [f"{d}: countries Betfair offers for the day: {cs or '-'}"]

    def count(label, countries):
        try:
            kw = {} if countries is None else {"countries_collection": countries}
            files = bf.client.historic.get_file_list(
                "Tennis", "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month),
                str(d.year), market_types_collection=["MATCH_ODDS"], file_type_collection=["M"], **kw)
            out.append(f"  {label}: {len(files)} files")
        except Exception as e:  # noqa: BLE001
            out.append(f"  {label}: ERROR {str(e)[:120]}")
        time.sleep(SLEEP * 2)

    count("country list (what the download used)", cs)
    count("no country filter", None)
    count("country list + blank", cs + [""])
    count("empty list", [])
    try:
        opts = bf.client.historic.get_collection_options(
            "Tennis", "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month), str(d.year),
            market_types_collection=["MATCH_ODDS"])
        out.append("  countries with counts: " + ", ".join(
            f"{c.get('name')!r}:{c.get('count')}" for c in opts.get("countriesCollection") or []))
    except Exception as e:  # noqa: BLE001
        out.append(f"  options: ERROR {str(e)[:120]}")
    return "\n".join(out)
