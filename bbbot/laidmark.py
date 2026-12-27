"""The ⚠️ on Rule L's list (Harry 27 Dec: 'people must be laying it'): Betfair Exchange, after commission, is 25%+ bigger than our price as well as the bookie.
laid.py's rule exactly. 2025: -20.9% off the worth of bets like it, five horses short of being judged; the locked 2026: -20.5%, PASSED.

Betfair's price comes from the price history the test read, at the minute the list was logged (the test used 6pm). It never picks or drops a bet.
Written down before the first marked bet, GB and Ireland together, as they'd be paid: after 100 marked bets, are they worth less against SP than the clear ones?"""
from __future__ import annotations

import time
from bisect import bisect_right
from datetime import datetime, timezone

from . import ownlive
from .livetest import norm
from .shorten import exchange_line
from .snipe import net
from .tenam import PAUSE, _ask

SIGN, TARGET = "⚠️", 100
TABLE = "CREATE TABLE IF NOT EXISTS ownlaid (tab TEXT, day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, ex REAL, red INTEGER, PRIMARY KEY (tab, day, race_id, horse_id))"


def _has(db, t: str) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone())


def mark(db, api, pause: float = PAUSE) -> int:
    """Look up Betfair's price for every logged bet that hasn't got one. A bet whose prices can't be fetched is left for next time."""
    db.execute(TABLE)
    todo = []
    for region in ("GB", "IRE"):
        tab = ownlive.TAB[region]
        if _has(db, tab):
            todo += [(tab, *r) for r in db.execute(f"SELECT day, race_id, horse_id, horse, ours, ts FROM {tab} t WHERE bet=1 AND NOT EXISTS (SELECT 1 FROM ownlaid o WHERE o.tab=? AND o.day=t.day"
                                                   " AND o.race_id=t.race_id AND o.horse_id=t.horse_id)", (tab,))]
    n = gone = 0
    for tab, day, rid, hid, horse, ours, ts in todo:
        odds = _ask(api, rid, hid, pause)
        gone = gone + 1 if odds is None else 0
        if odds == "refused" or gone == 3:                                # the feed is down: don't hold the evening message up
            break
        if odds:
            line = exchange_line(odds)
            k = bisect_right([t for t, _p in line], datetime.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)) - 1
            ex = line[k][1] if k >= 0 else None
            db.execute("INSERT OR IGNORE INTO ownlaid VALUES (?,?,?,?,?,?,?)", (tab, day, rid, hid, horse, ex, None if ex is None else int(net(ex) >= ownlive.EDGE * ours)))
            db.commit()
            n += 1
        time.sleep(pause)
    return n


def marked(db) -> dict:
    """{(day, horse's name): (red flag, Betfair's price)} for every bet Betfair had a price for."""
    return {(d, norm(h)): (bool(r), ex) for d, h, r, ex in db.execute("SELECT day, horse, red, ex FROM ownlaid WHERE ex IS NOT NULL")} if _has(db, "ownlaid") else {}


def score(hist) -> str:
    m = marked(hist.db)
    rows = [r for r in ownlive.paid(hist) if (r["day"], r["key"]) in m]
    if not rows:
        return ""
    yes, no = ([r for r in rows if m[(r["day"], r["key"])][0] is w] for w in (True, False))
    return ownlive.paid_line(yes, f"{SIGN} BETFAIR TOO BIG AS WELL ({len(yes)} of {TARGET})") + "\n" + ownlive.paid_line(no, "   clear, only the bookies are")
