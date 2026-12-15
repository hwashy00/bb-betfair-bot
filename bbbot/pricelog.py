"""Every-runner price log (from 15 Dec 2026), so future tests aren't stuck with a 1-in-15 random sample.

cardpx: best + median bookie price for EVERY GB/IRE runner, snapshotted the night before (17:30 job, 'night')
        and in the morning (10:55 bot start, 'morning'). First write wins per (day, horse, at).
bspall: Betfair SP for EVERY runner in every GB/IRE win market the paper bot sees, stored once the race is off.
"""
from __future__ import annotations

import logging
import statistics
from datetime import datetime, timezone

from .history import bookie_prices

log = logging.getLogger(__name__)


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS cardpx (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, course TEXT,"
               " off TEXT, at TEXT, best REAL, bookie TEXT, median REAL, nbk INTEGER, ts TEXT,"
               " PRIMARY KEY (day, horse_id, at))")
    db.execute("CREATE TABLE IF NOT EXISTS bspall (day TEXT, market_id TEXT, sel INTEGER, horse TEXT, venue TEXT,"
               " start TEXT, bsp REAL, PRIMARY KEY (market_id, sel))")
    db.commit()


def snapshot(db, cards: list[dict], day: str, at: str) -> int:
    """Log every GB/IRE runner's best and median bookie price. Returns rows written. Never raises."""
    try:
        ensure(db)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        rows = []
        for rc in cards or []:
            if str(rc.get("region", "")).upper() not in ("GB", "IRE"):
                continue
            for r in rc.get("runners") or []:
                px = bookie_prices(r.get("odds"))
                if not px or not r.get("horse_id"):
                    continue
                best, bk = max(px)
                rows.append((day, rc.get("race_id"), r.get("horse_id"), r.get("horse"), rc.get("course"),
                             rc.get("off_time"), at, best, bk, statistics.median(p for p, _ in px), len(px), ts))
        db.executemany("INSERT OR IGNORE INTO cardpx VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.commit()
        return len(rows)
    except Exception:  # noqa: BLE001 - logging prices must never break the nightly list or the bot
        log.exception("pricelog snapshot")
        return 0


def save_bsp(db, day: str, markets: list[dict], sps: dict) -> int:
    """sps: (market_id, selection_id) -> BSP. markets: the bot's market list (runners: sel -> name)."""
    try:
        ensure(db)
        mk = {m["market_id"]: m for m in markets}
        rows = []
        for (mid, sel), sp in sps.items():
            m = mk.get(mid)
            if m:
                rows.append((day, mid, sel, m["runners"].get(sel), m.get("venue"), m["start"].isoformat(), sp))
        db.executemany("INSERT OR IGNORE INTO bspall VALUES (?,?,?,?,?,?,?)", rows)
        db.commit()
        return len(rows)
    except Exception:  # noqa: BLE001
        log.exception("pricelog bsp")
        return 0


def status(db) -> str:
    ensure(db)
    out = ["📒 Every-runner price log (since 15 Dec 2026):"]
    for at, n, d in db.execute("SELECT at, COUNT(*), COUNT(DISTINCT day) FROM cardpx GROUP BY at"):
        out.append(f"  bookie prices '{at}': {n} runners over {d} days")
    n, d = db.execute("SELECT COUNT(*), COUNT(DISTINCT day) FROM bspall").fetchone()
    out.append(f"  Betfair SP, every runner: {n} runners over {d} days")
    return "\n".join(out)
