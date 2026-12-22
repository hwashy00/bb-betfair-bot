"""Warns on Telegram when the live test bot misses its 30-min prices (Harry 22 Dec: 17-19 Dec failed and nobody knew).

Runs from cron every 10 minutes, OUTSIDE the bot, so it still speaks up if the bot has crashed or never started.
The bot writes the day's markets to `livemkt` when it starts; every one whose 30-min window has closed must have prices
in `livepx`. Silent when all is well. At most one message an hour, and only if more races have been missed."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)
DUE = timedelta(minutes=22)  # the 30-min window closes at 24 min before the off
STARTED_BY = (11, 10)  # UTC - the bot starts at 10:55


def register(db, day: str, markets: list[dict], now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    db.execute("CREATE TABLE IF NOT EXISTS livemkt (day TEXT, market_id TEXT PRIMARY KEY, venue TEXT, start TEXT,"
               " seen TEXT, closed INTEGER DEFAULT 0)")
    db.executemany("INSERT OR IGNORE INTO livemkt (day, market_id, venue, start, seen) VALUES (?,?,?,?,?)",
                   [(day, m["market_id"], m.get("venue") or "", m["start"].isoformat(), now.isoformat())
                    for m in markets])
    db.commit()


def missed(db, day: str, now: datetime) -> tuple[list[str], int, int]:
    """(races missed as 'HH:MM Venue', races that should have a 30-min price by now, markets the bot knows about)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='livemkt'").fetchone():
        return [], 0, 0
    rows = db.execute("SELECT market_id, venue, start, seen, closed FROM livemkt WHERE day=? ORDER BY start",
                      (day,)).fetchall()
    got = {r[0] for r in db.execute("SELECT DISTINCT market_id FROM livepx WHERE day=? AND snap='p30'", (day,))}
    due = [(mid, v, datetime.fromisoformat(st)) for mid, v, st, seen, closed in rows
           if not closed and datetime.fromisoformat(st) - DUE <= now
           and datetime.fromisoformat(st) - timedelta(minutes=30) >= datetime.fromisoformat(seen)]
    return [f"{st:%H:%M} {v}" for mid, v, st in due if mid not in got], len(due), len(rows)


def check(db, day: str, now: datetime, races_left, state_file: Path) -> str | None:
    """The warning to send now, or None. races_left() = races still to come today (only asked if the bot isn't on)."""
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    if state.get("day") != day:
        state = {"day": day, "n": 0, "ts": None, "off": False}
    miss, due, known = missed(db, day, now)
    txt = None
    if not known:
        if (now.hour, now.minute) >= STARTED_BY and not state["off"] and races_left() > 0:
            txt = ("⚠️ LIVE TEST BOT ISN'T RUNNING - there's racing today but it hasn't started, so no rule can bet.\n"
                   "Send Claude the end of its log: tail -30 /tmp/bspbot.log")
            state["off"] = True
    elif len(miss) > state["n"] and (state["ts"] is None
                                     or now - datetime.fromisoformat(state["ts"]) >= timedelta(minutes=60)):
        txt = (f"⚠️ LIVE TEST BOT MISSED PRICES - no 30-min prices for {len(miss)} of {due} races so far today: "
               + ", ".join(miss[-6:]) + ".\nRules can't bet in those. Send Claude the end of its log: "
               "tail -30 /tmp/bspbot.log")
        state["n"], state["ts"] = len(miss), now.isoformat()
    if txt:
        state_file.write_text(json.dumps(state))
    return txt
