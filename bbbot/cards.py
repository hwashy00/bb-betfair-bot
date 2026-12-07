"""Historical Pro racecards (Racing API Pro, back to 2023-01-23): bookie odds + history, wind surgery,
trainer location, previous trainers, RPR/TS - everything known BEFORE the race. Resumable."""
from __future__ import annotations

import json
import logging
import time
import zlib
from collections import Counter
from datetime import date, timedelta

log = logging.getLogger(__name__)
FIRST = date(2023, 1, 23)


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS card_days (day TEXT PRIMARY KEY, n INTEGER)")
    db.commit()


def download(hist, api, start: date = FIRST, end: date | None = None) -> int:
    db = hist.db
    _ensure(db)
    end = end or date.today() - timedelta(days=1)
    done = {r[0] for r in db.execute("SELECT day FROM card_days")}
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    todo = [d.isoformat() for d in days if d.isoformat() not in done]
    log.info("cards: %d days stored, %d to fetch", len(done), len(todo))
    got = 0
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        n, skip = 0, 0
        while True:
            try:
                data = api._get("/v1/racecards/pro", date=d, limit=100, skip=skip)
            except RuntimeError as e:
                if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                    raise SystemExit(f"Racing API refused ({str(e)[:60]}) - Pro plan needed")
                log.warning("cards %s: %s", d, str(e)[:120])
                break
            cards = data.get("racecards") or []
            for rc in cards:
                if str(rc.get("region", "")).upper() not in ("GB", "IRE"):
                    continue
                rid = rc.get("race_id")
                if rid:
                    db.execute("INSERT OR REPLACE INTO cards VALUES (?,?,?)",
                               (rid, d, zlib.compress(json.dumps(rc, separators=(",", ":")).encode(), 6)))
                    n += 1
            total = int(data.get("total") or 0)
            skip += len(cards)
            if not cards or skip >= total:
                break
        db.execute("INSERT OR REPLACE INTO card_days VALUES (?,?)", (d, n))
        got += n
        if i % 25 == 0:
            db.commit()
            rate = i / (time.time() - t0)
            log.info("cards: %d/%d days (%d races, ~%.0f min left)", i, len(todo), got, (len(todo) - i) / rate / 60)
    db.commit()
    return got


def cards(hist):
    for rid, d, raw in hist.db.execute("SELECT race_id, date, raw FROM cards ORDER BY date"):
        yield rid, d, json.loads(zlib.decompress(raw))


def coverage(hist) -> str:
    """How much of the useful stuff is actually filled in."""
    c = Counter()
    for _rid, _d, rc in cards(hist):
        c["races"] += 1
        for rn in rc.get("runners") or []:
            c["runners"] += 1
            odds = rn.get("odds") or []
            priced = [o for o in odds if str(o.get("decimal") or "-") not in ("-", "")]
            c["runners with a bookie price"] += bool(priced)
            c["runners with price history"] += any(o.get("history") for o in odds)
            c["wind_surgery set"] += bool(rn.get("wind_surgery"))
            c["trainer_location set"] += bool(rn.get("trainer_location"))
            c["prev_trainers set"] += bool(rn.get("prev_trainers"))
            c["rpr set"] += str(rn.get("rpr") or "-") not in ("-", "")
            c["medical set"] += bool(rn.get("medical"))
    if not c["races"]:
        return "No cards yet - run cardsdl."
    out = [f"{c['races']} races, {c['runners']} runners"]
    for k, v in c.items():
        if k not in ("races", "runners"):
            out.append(f"  {k}: {v} ({v / max(c['runners'], 1):.0%})")
    # one example of price history, so we can see its shape
    for _rid, _d, rc in cards(hist):
        for rn in rc.get("runners") or []:
            for o in rn.get("odds") or []:
                if o.get("history"):
                    out.append("example history: " + json.dumps(o, default=str)[:500])
                    return "\n".join(out)
    return "\n".join(out)
