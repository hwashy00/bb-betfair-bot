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


def time_coverage(db, n: int = 3000) -> str:
    """Harry 19 Dec: do the stored careers (Racing API /v1/horses/{id}/results, back to ~2014) carry each run's
    finishing TIME? If so we have years of raw times already, not just the last 12 months."""
    import collections
    yrs = collections.defaultdict(lambda: [0, 0, 0, 0, 0])  # runs, own time, race time, own comment, field comments
    sample = None
    for hid, raw in db.execute("SELECT horse_id, raw FROM careers LIMIT ?", (n,)):
        for r in unpack(raw):
            me = r
            if isinstance(r.get("runners"), list):
                me = next((x for x in r["runners"] if x.get("horse_id") == hid), r)
            y = str(r.get("date") or r.get("day") or "")[:4]
            if not y:
                continue
            k = yrs[y]
            k[0] += 1
            k[1] += str(me.get("time") or "").strip() not in ("", "-", "None")
            k[2] += bool(str(r.get("winning_time_detail") or r.get("winning_time") or "").strip())
            k[3] += bool(str(me.get("comment") or "").strip())
            rs = r.get("runners") or []
            k[4] += sum(1 for x in rs if str(x.get("comment") or "").strip()) / max(len(rs), 1) if rs else 0
            if sample is None:
                sample = (sorted(r.keys()), sorted(me.keys()) if me is not r else None,
                          {k_: r.get(k_) for k_ in r if "time" in k_.lower()},
                          {k_: me.get(k_) for k_ in me if "time" in k_.lower()} if me is not r else None)
    out = [f"careers checked: {n} horses"]
    for y in sorted(yrs):
        a, b, c, d, e = yrs[y]
        out.append(f"  {y}  {a:6d} runs  own time {b / a:4.0%}  race/winning time {c / a:4.0%}  own comment {d / a:4.0%}"
                   f"  whole-field comments {e / a:4.0%}")
    out.append(f"sample run fields: {sample}")
    return "\n".join(out)
