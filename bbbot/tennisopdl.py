"""Download Pinnacle's timed Challenger prices for 2026 from OddsPapi into tennisop.sqlite (Harry 24 Dec).

Match lists use the monthly requests (one per 9 days of the year, about 40); the price histories don't, but only one call per ~5 s is
allowed, so a year takes most of a day. Safe to stop and start: finished matches are remembered. Only counts are printed, never prices -
September to December is to stay unseen until a rule has been fixed on January to August."""
from __future__ import annotations

import fcntl
import json
import sqlite3
import time
import zlib
from datetime import date, timedelta

from .dartsop import Client, _list
from .tennisop import PIN, TENNIS, WINNER, _when, challenger, finished, total_ids

START, SPAN, GAP = date(2026, 1, 1), 9, 5.2


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS fx (fid TEXT PRIMARY KEY, start TEXT, p1 TEXT, p2 TEXT, event TEXT, raw TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS listed (a TEXT PRIMARY KEY)")        # date ranges done with
    # px = zlib JSON {outcome: [[time, price, active], ...]} oldest first; n = how many prices (0 = Pinnacle had none)
    db.execute("CREATE TABLE IF NOT EXISTS px (fid TEXT, book TEXT, n INTEGER, px BLOB, PRIMARY KEY (fid, book))")
    db.commit()
    return db


def shrink(hist, book: str) -> dict:
    books = (hist.get("bookmakers") if isinstance(hist, dict) else None) or {}
    one = books.get(book) or (next(iter(books.values())) if len(books) == 1 else None) or {}
    out = {}
    for k, od in (((one.get("markets") or {}).get(WINNER) or {}).get("outcomes") or {}).items():
        s = [[x["createdAt"], x["price"], bool(x.get("active", True))] for pl in (od.get("players") or {}).values()
             for x in (pl if isinstance(pl, list) else [pl]) if isinstance(x, dict) and x.get("price") and x.get("createdAt")]
        out[str(k)] = sorted(s)
    return out


def lists(db, c, today: date) -> None:
    a = START
    while a < today:
        b = min(a + timedelta(days=SPAN - 1), today - timedelta(days=1))
        if not db.execute("SELECT 1 FROM listed WHERE a=?", (a.isoformat(),)).fetchone():
            fl = _list(c.get("/fixtures", sportId=TENNIS, **{"from": a.isoformat(), "to": b.isoformat()}))
            rows = [(str(f["fixtureId"]), str(f["startTime"]), str(f.get("participant1Name")), str(f.get("participant2Name")), str(f.get("tournamentName")), json.dumps(f))
                    for f in fl if challenger(f) and finished(f) and _when(f.get("startTime")) and f.get("fixtureId")]
            db.executemany("INSERT OR REPLACE INTO fx VALUES (?,?,?,?,?,?)", rows)
            if b == a + timedelta(days=SPAN - 1) and (today - b).days > 2:      # the latest stretch is listed again next time
                db.execute("INSERT OR IGNORE INTO listed VALUES (?)", (a.isoformat(),))
            db.commit()
            print(f"  {a} to {b}: {len(rows)} Challenger matches", flush=True)
        a = b + timedelta(days=1)


def shrink_all(hist, book: str, until) -> dict:
    """{market id: {outcome id: [[time, price, active], ...]}} - every Pinnacle market, pre-match prices only, oldest first."""
    books = (hist.get("bookmakers") if isinstance(hist, dict) else None) or {}
    one = books.get(book) or (next(iter(books.values())) if len(books) == 1 else None) or {}
    out = {}
    for mid, m in (one.get("markets") or {}).items():
        got = {}
        for k, od in (m.get("outcomes") or {}).items():
            s = [[x["createdAt"], x["price"], bool(x.get("active", True))] for pl in (od.get("players") or {}).values()
                 for x in (pl if isinstance(pl, list) else [pl]) if isinstance(x, dict) and x.get("price") and (t := _when(x.get("createdAt"))) and t <= until]
            if s:
                got[str(k)] = sorted(s)
        if got:
            out[str(mid)] = got
    return out


def _each(db, c, todo: list, book: str, table: str, pack, sleep) -> str | None:
    """One price history at a time into a table. Returns why it stopped early, or None."""
    print(f"  {len(todo)} matches to fetch, about {len(todo) * GAP / 3600:.1f} hours", flush=True)
    row = 0
    for i, fid in enumerate(todo, 1):
        try:
            n, px = pack(fid, c.get("/historical-odds", gap=GAP, fixtureId=fid, bookmakers=book))
            db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?,?,?,?)", (fid, book, n, zlib.compress(json.dumps(px).encode())))
            db.commit()
            row = 0
        except Exception as e:  # noqa: BLE001   the message never holds the key (see Client) - other errors: name only
            why = str(e) if isinstance(e, RuntimeError) else type(e).__name__
            row += 1
            if "403" in why or "401" in why or row >= 20:
                return f"STOPPED after {i - 1} matches: {why}. Nothing lost - run it again later."
            sleep(min(30 * row, 300))
        if i % 200 == 0:
            print(f"  {i}/{len(todo)}", flush=True)
    return None


def run(key: str, base, book: str = PIN, c=None, today: date | None = None, sleep=time.sleep, every: bool = False) -> str:
    """every=False: match winner into px. every=True (Harry 2 Jan 2027, for over/unders): all Pinnacle's markets, pre-match, into pxall."""
    lock = open(base / "tennisop.sqlite-lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return "Already running - leave it be."
    db, c = connect(str(base / "tennisop.sqlite")), c or Client(key)
    table = "pxall" if every else "px"
    try:
        lists(db, c, today or date.today())
        if every:       # what each market id is (which line, which side is over): kept whole, needed to read pxall
            db.execute("CREATE TABLE IF NOT EXISTS pxall (fid TEXT, book TEXT, n INTEGER, px BLOB, PRIMARY KEY (fid, book))")      # n = total games lines
            db.execute("CREATE TABLE IF NOT EXISTS mkts (id TEXT PRIMARY KEY, raw TEXT)")
            mk = [x for x in _list(c.get("/markets", sportId=TENNIS)) if isinstance(x, dict)]
            db.executemany("INSERT OR REPLACE INTO mkts VALUES (?,?)", [(str(x.get("marketId") or x.get("id")), json.dumps(x)) for x in mk])
            db.commit()
            ids = total_ids(mk)
            if not ids:
                return "STOPPED: no total games markets in their list."
    except RuntimeError as e:
        return f"STOPPED on the lists: {e}. Nothing lost - run it again later."
    todo = [f for f, in db.execute(f"SELECT fid FROM fx WHERE fid NOT IN (SELECT fid FROM {table} WHERE book=?) ORDER BY start", (book,))]
    if every:
        def until(fid):
            start, raw = db.execute("SELECT start, raw FROM fx WHERE fid=?", (fid,)).fetchone()
            return max(t for t in (_when(start), _when(json.loads(raw).get("trueStartTime"))) if t)

        def pack(fid, h):
            px = shrink_all(h, book, until(fid))
            return sum(k in ids and len(v) == 2 for k, v in px.items()), px
    else:
        def pack(fid, h):
            px = shrink(h, book)
            return sum(map(len, px.values())), px
    why = _each(db, c, todo, book, table, pack, sleep)
    if why:
        return why
    n, got = db.execute(f"SELECT COUNT(*), SUM(n > 0) FROM {table} WHERE book=?", (book,)).fetchone()
    bad = db.execute(f"SELECT COUNT(*) FROM fx WHERE fid NOT IN (SELECT fid FROM {table} WHERE book=?)", (book,)).fetchone()[0]
    return (f"FINISHED: {n} matches, {got or 0} with {'over/under games lines' if every else 'Pinnacle prices'}"
            + (f" · {bad} failed, run it again to pick them up" if bad else ""))
