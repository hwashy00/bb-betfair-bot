"""Full career records for every horse in the history (Racing API Pro: /v1/horses/{id}/results).

Resumable: horses already stored are skipped. Most recently active horses go first, so the useful
ones land early. Runs at the client's 5 requests/second limit.
"""
from __future__ import annotations

import json
import logging
import time
import zlib

log = logging.getLogger(__name__)


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS careers (horse_id TEXT PRIMARY KEY, fetched TEXT, n INTEGER, raw TEXT)")
    db.commit()


def horse_ids(hist) -> list[str]:
    """Every horse in the stored results, most recent run first."""
    last: dict[str, str] = {}
    for day, rc in hist.races():
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            if hid and day >= last.get(hid, ""):
                last[hid] = day
    return sorted(last, key=lambda h: last[h], reverse=True)


def fetch_career(api, horse_id: str, page: int = 50) -> list[dict]:
    out, skip = [], 0
    while True:
        data = api._get(f"/v1/horses/{horse_id}/results", limit=page, skip=skip)
        rows = data.get("results") or []
        out.extend(rows)
        total = data.get("total")
        if len(rows) < page or (total is not None and len(out) >= int(total)):
            return out
        skip += page


def download(hist, api, limit: int | None = None) -> tuple[int, int]:
    _ensure(hist.db)
    have = {r[0] for r in hist.db.execute("SELECT horse_id FROM careers")}
    todo = [h for h in horse_ids(hist) if h not in have]
    if limit:
        todo = todo[:limit]
    log.info("careers: %d stored, %d to fetch", len(have), len(todo))
    got = errors = 0
    t0 = time.time()
    for i, hid in enumerate(todo, 1):
        try:
            runs = fetch_career(api, hid)
        except RuntimeError as e:
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 403" in msg:
                raise SystemExit(f"Racing API refused ({msg[:60]}) - Pro plan needed for horse careers")
            errors += 1
            if errors > 200 and errors > got:
                raise SystemExit(f"too many errors, last: {msg[:120]}")
            continue
        hist.db.execute("INSERT OR REPLACE INTO careers VALUES (?,?,?,?)",
                        (hid, time.strftime("%Y-%m-%d"), len(runs), pack(runs)))
        got += 1
        if i % 200 == 0:
            hist.db.commit()
            rate = i / (time.time() - t0)
            log.info("careers: %d/%d (%.1f/s, ~%.0f min left, %d errors)", i, len(todo), rate,
                     (len(todo) - i) / rate / 60, errors)
    hist.db.commit()
    return got, errors


def pack(runs: list[dict]) -> bytes:
    return zlib.compress(json.dumps(runs, separators=(",", ":")).encode(), 6)


def unpack(raw) -> list[dict]:
    """Careers are stored zlib-compressed (about 10x smaller); early rows may be plain JSON text."""
    if isinstance(raw, (bytes, bytearray)):
        return json.loads(zlib.decompress(raw))
    return json.loads(raw)


def career(hist, horse_id: str) -> list[dict]:
    row = hist.db.execute("SELECT raw FROM careers WHERE horse_id=?", (horse_id,)).fetchone()
    return unpack(row[0]) if row else []
