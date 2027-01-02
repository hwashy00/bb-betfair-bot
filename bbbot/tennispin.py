"""Harry 2 Jan 2027: 'I want to go for tennis but I need all Pinnacle closing lines'.

OddsPapi has Pinnacle's old prices from January 2026 and no earlier. `tennisop --download --lines` fetches every Pinnacle market for the Challengers; this does every OTHER singles match and then works
out the opening and closing price of everything, Challengers included:

  tennisop --closing            lists 2026's finished singles (about 40 of the monthly requests), then one match every 5 seconds: main tour first, then WTA 125s, then ITF. If the Challenger download is
                                still going it waits its turn, because they share the one-call-per-5-seconds limit. Stop and start as you like.
  tennisop --closing --count    no downloading: just the closing lines from what's there, and how many.

Same file (tennisop.sqlite). fxall = every match and its level. pxall = every price move of every market (shared with the Challenger download). pinclose = one row per match, market and side:
first price and when, CLOSING price and when. Closing = the last price on offer at or before the real start (the listed start if the real one isn't given), suspended prices skipped.

ONLY COUNTS ARE EVER PRINTED. 2026 is the year kept back: no price or result is to be read until Harry has agreed how it's split.
Main-tour match-winner closing prices for 2013-25 are already in `todds` (tennis-data.co.uk). There is no free source of Pinnacle's older Challenger, ITF or over/under prices."""
from __future__ import annotations

import fcntl
import json
import time
import zlib
from collections import Counter
from datetime import date, timedelta

from .dartsop import Client, _list
from .tennisop import PIN, TENNIS, _when, finished, total_ids
from .tennisopdl import GAP, SPAN, START, _each, connect, shrink_all

ORDER = ("main tour", "WTA 125", "ITF", "Challenger")


def level(fx: dict) -> str | None:
    """None = doubles, juniors, exhibitions, made-up matches."""
    cat, tour = str(fx.get("categoryName") or "").lower(), str(fx.get("tournamentName") or "").lower()
    names, low = f"{fx.get('participant1Name')} {fx.get('participant2Name')}", f"{cat} {tour}"
    if "/" in names or any(x in low for x in ("doubles", "simulated", "srl", "junior", "boys", "girls", "exhibition", "legends", "wheelchair", "utr", "virtual")):
        return None
    if "challenger" in cat:
        return None if "women" in low else "Challenger"
    if "125" in cat:
        return "WTA 125"
    if "itf" in cat:
        return "ITF"
    return "main tour" if any(x in cat for x in ("atp", "wta", "grand slam", "united cup", "davis", "billie jean")) else None


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS fxall (fid TEXT PRIMARY KEY, start TEXT, real_start TEXT, level TEXT, p1 TEXT, p2 TEXT, event TEXT, raw TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS listedall (a TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS pxall (fid TEXT, book TEXT, n INTEGER, px BLOB, PRIMARY KEY (fid, book))")
    db.execute("CREATE TABLE IF NOT EXISTS mkts (id TEXT PRIMARY KEY, raw TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS pinclose (fid TEXT, market TEXT, side TEXT, first REAL, first_at TEXT, close REAL, close_at TEXT, moves INTEGER, PRIMARY KEY (fid, market, side)) WITHOUT ROWID")
    db.execute("CREATE TABLE IF NOT EXISTS pinclose_done (fid TEXT PRIMARY KEY)")
    db.commit()


def lists(db, c, today: date) -> Counter:
    a, other = START, Counter()
    while a < today:
        b = min(a + timedelta(days=SPAN - 1), today - timedelta(days=1))
        if not db.execute("SELECT 1 FROM listedall WHERE a = ?", (a.isoformat(),)).fetchone():
            n = Counter()
            for f in _list(c.get("/fixtures", sportId=TENNIS, **{"from": a.isoformat(), "to": b.isoformat()})):
                if not (finished(f) and _when(f.get("startTime")) and f.get("fixtureId")):
                    continue
                k = level(f)
                if not k:
                    other[str(f.get("categoryName"))] += 1
                    continue
                n[k] += 1
                db.execute("INSERT OR REPLACE INTO fxall VALUES (?,?,?,?,?,?,?,?)", (str(f["fixtureId"]), str(f["startTime"]), str(f.get("trueStartTime") or ""), k, str(f.get("participant1Name")),
                                                                                str(f.get("participant2Name")), str(f.get("tournamentName")), json.dumps(f)))
            if b == a + timedelta(days=SPAN - 1) and (today - b).days > 2:
                db.execute("INSERT OR IGNORE INTO listedall VALUES (?)", (a.isoformat(),))
            db.commit()
            print(f"  {a} to {b}: " + (" · ".join(f"{k} {n[k]}" for k in ORDER if n[k]) or "none"), flush=True)
        a = b + timedelta(days=1)
    return other


def off(start: str, real: str):
    """When it really started, or was down to."""
    return _when(real) or _when(start)


def closing(px: dict, start) -> list[tuple]:
    """[(market, side, first, first_at, close, close_at, moves)] from every price move. Nothing after the start, nothing while it was suspended."""
    out = []
    for mid, sides in px.items():
        for side, moves in sides.items():
            s = [(t, p) for t, p, on in moves if on and p and p > 1 and (w := _when(t)) and w <= start]
            if s:
                out.append((mid, side, s[0][1], s[0][0], s[-1][1], s[-1][0], len(s)))
    return out


def close_up(db) -> int:
    """Opening and closing prices for every match whose prices are in and haven't been done."""
    todo = db.execute("SELECT p.fid, COALESCE(a.start, f.start), COALESCE(a.real_start, ''), f.raw FROM pxall p LEFT JOIN fxall a ON a.fid = p.fid LEFT JOIN fx f ON f.fid = p.fid"
                      " WHERE p.book = ? AND p.fid NOT IN (SELECT fid FROM pinclose_done)", (PIN,)).fetchall()
    for i, (fid, start, real, raw) in enumerate(todo, 1):
        t = off(start or "", real or (str(json.loads(raw).get("trueStartTime") or "") if raw else ""))
        if t:
            px = json.loads(zlib.decompress(db.execute("SELECT px FROM pxall WHERE fid = ? AND book = ?", (fid, PIN)).fetchone()[0]))
            db.executemany("INSERT OR REPLACE INTO pinclose VALUES (?,?,?,?,?,?,?,?)", [(fid, *r) for r in closing(px, t)])
        db.execute("INSERT OR REPLACE INTO pinclose_done VALUES (?)", (fid,))
        if i % 500 == 0:
            db.commit()
    db.commit()
    return len(todo)


def kinds(db) -> dict[str, str]:
    """{market id: 'match winner', 'over/under games', 'games handicap', 'other'}."""
    ms = [(k, json.loads(raw)) for k, raw in db.execute("SELECT id, raw FROM mkts")]
    out, games = {}, total_ids([m for _k, m in ms])
    for k, m in ms:
        n, per = str(m.get("marketName") or m.get("name") or "").lower(), str(m.get("period") or "result").lower()
        whole = per in ("result", "fulltime", "match", "")
        out[k] = "over/under games" if k in games else ("match winner" if "winner" in n and "set" not in n else "games handicap" if ("handicap" in n or "spread" in n) and "set" not in n else f"other ({n}, {per})") if whole else f"other ({n}, {per})"
    return out


def count(db) -> str:
    """Counts only."""
    lv = {f: k for f, k in db.execute("SELECT fid, level FROM fxall")} | {f: "Challenger" for f, in db.execute("SELECT fid FROM fx")}
    kind, got, have, rest = kinds(db), {k: Counter() for k in ORDER}, Counter(lv.values()), Counter()
    in_ = Counter(lv.get(f, "Challenger") for f, in db.execute("SELECT fid FROM pxall WHERE book = ?", (PIN,)))
    for fid, mk in db.execute("SELECT DISTINCT fid, market FROM pinclose"):
        k = kind.get(mk, "other (no name)")
        got[lv.get(fid, "Challenger")][(fid, k)] += 1
        if k.startswith("other"):
            rest[k[7:-1]] += 1
    out = ["PINNACLE'S CLOSING LINES, singles, 2026 (counts only, no price shown)"]
    for k in ORDER:
        if have[k]:
            n = Counter(t for _f, t in got[k])
            out.append(f"  {k}: {have[k]} finished matches · {in_[k]} looked up · closing price for " + " · ".join(f"{t} {n[t]}" for t in ("match winner", "over/under games", "games handicap")))
    if rest:
        out.append("  also kept: " + ", ".join(f"{k} {n}" for k, n in rest.most_common(8)))
    return "\n".join(out)


def run(key: str, base, c=None, today: date | None = None, sleep=time.sleep, download: bool = True) -> str:
    db = connect(str(base / "tennisop.sqlite"))
    if not download:
        ensure(db)
        close_up(db)
        return count(db) + "\nFINISHED"
    lock = open(base / "tennisop.sqlite-lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("  the Challenger download is still going: waiting for it to finish, then this carries on by itself", flush=True)
        fcntl.flock(lock, fcntl.LOCK_EX)
    ensure(db)
    c = c or Client(key)
    try:
        other = lists(db, c, today or date.today())
        if not db.execute("SELECT 1 FROM mkts").fetchone():
            db.executemany("INSERT OR REPLACE INTO mkts VALUES (?,?)", [(str(x.get("marketId") or x.get("id")), json.dumps(x)) for x in _list(c.get("/markets", sportId=TENNIS)) if isinstance(x, dict)])
            db.commit()
    except RuntimeError as e:
        return f"STOPPED on the lists: {e}. Nothing lost - run it again later."
    if other:
        print("  left out: " + ", ".join(f"{k} {n}" for k, n in other.most_common(8)), flush=True)
    why = None
    for k in ORDER:
        todo = [f for f, in db.execute("SELECT fid FROM fxall WHERE level = ? AND fid NOT IN (SELECT fid FROM pxall WHERE book = ?) ORDER BY start DESC", (k, PIN))]
        if not todo:
            continue
        print(f"{k.upper()}", flush=True)
        at = {f: max(t for t in (_when(s), _when(r)) if t) for f, s, r in db.execute("SELECT fid, start, real_start FROM fxall WHERE level = ?", (k,))}

        def pack(fid, h, at=at):
            px = shrink_all(h, PIN, at[fid])
            return len(px), px
        why = _each(db, c, todo, PIN, "pxall", pack, sleep)
        close_up(db)
        if why:
            break
    close_up(db)
    return count(db) + "\n" + (why or "FINISHED")
