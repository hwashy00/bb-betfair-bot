"""Old seasons (2016-2023) via Racing API Pro trainer results: full races, every runner, SP (no BSP before 2024).
Snowball over trainers: start from every trainer we know; each race found adds its runners' trainers.
Resumable per (trainer, year)."""
from __future__ import annotations

import json
import logging
import time
import zlib

log = logging.getLogger(__name__)


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS oldraces (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS oldtrainers (trainer_id TEXT, year INTEGER, n INTEGER,"
               " PRIMARY KEY (trainer_id, year))")
    db.commit()


def _retry(fn, *a):
    """Wait (up to ~30 min) if another job, e.g. the 17:30 rebuild, holds the database."""
    import sqlite3
    for _ in range(60):
        try:
            return fn(*a)
        except sqlite3.OperationalError as e:
            if "locked" not in str(e):
                raise
            log.info("database busy (another job) - waiting 30s")
            time.sleep(30)
    return fn(*a)


def download(hist, api, first: int = 2016, last: int = 2023) -> int:
    db = hist.db
    _ensure(db)
    known = {t for (t,) in db.execute("SELECT DISTINCT trainer_id FROM runs WHERE trainer_id IS NOT NULL")}
    have = {r for (r,) in db.execute("SELECT race_id FROM oldraces")}
    got = 0
    for year in range(last, first - 1, -1):
        done = {t for (t,) in db.execute("SELECT trainer_id FROM oldtrainers WHERE year=?", (year,))}
        queue = [t for t in known if t not in done]
        t0, i = time.time(), 0
        while queue:
            tid = queue.pop()
            i += 1
            skip, n = 0, 0
            batch: list = []
            while True:
                try:
                    data = api._get(f"/v1/trainers/{tid}/results", start_date=f"{year}-01-01",
                                    end_date=f"{year}-12-31", limit=100, skip=skip)
                except RuntimeError as e:
                    if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                        raise SystemExit(f"Racing API refused ({str(e)[:60]})")
                    break
                res = data.get("results") or []
                for rc in res:
                    if str(rc.get("region", "")).upper() not in ("GB", "IRE"):
                        continue
                    rid = rc.get("race_id")
                    for rn in rc.get("runners") or []:
                        t2 = rn.get("trainer_id")
                        if t2 and t2 not in known:
                            known.add(t2)
                            queue.append(t2)
                    if rid and rid not in have:
                        have.add(rid)
                        batch.append((rid, rc.get("date"),
                                      zlib.compress(json.dumps(rc, separators=(",", ":")).encode(), 6)))
                        got += 1
                        n += 1
                skip += len(res)
                if not res or skip >= int(data.get("total") or 0):
                    break
            def save(batch=batch, tid=tid, n=n):
                db.executemany("INSERT OR IGNORE INTO oldraces VALUES (?,?,?)", batch)
                db.execute("INSERT OR REPLACE INTO oldtrainers VALUES (?,?,?)", (tid, year, n))
                db.commit()  # short write each trainer, so other jobs can get in
            _retry(save)
            if i % 100 == 0:
                log.info("old %d: %d trainers done, %d queued, %d new races so far (%.0f min)",
                         year, i, len(queue), got, (time.time() - t0) / 60)
        log.info("old %d finished: %d races stored in total", year,
                 db.execute("SELECT COUNT(*) FROM oldraces").fetchone()[0])
    return got


def races(hist):
    try:
        cur = hist.db.execute("SELECT raw FROM oldraces")
    except Exception:  # noqa: BLE001
        return
    for (raw,) in cur:
        yield json.loads(zlib.decompress(raw))
