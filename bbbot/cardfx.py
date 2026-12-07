"""Pre-race facts from the historical Pro racecards, per (race, horse):
best bookie price + when it was taken, wind surgery, new yard, how far the horse travelled, prize money."""
from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter, defaultdict
from datetime import datetime

from .cards import cards
from .courses import _clean

log = logging.getLogger(__name__)
GEO = "https://geocoding-api.open-meteo.com/v1/search"


def _dec(x):
    try:
        v = float(str(x))
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def _km(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    h = (math.sin((la2 - la1) * p / 2) ** 2
         + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def geocode(db, names: dict[str, str], session=None) -> dict:
    """{name: country} -> {name: (lat, lon)} via Open-Meteo geocoding, cached in the db."""
    import requests
    db.execute("CREATE TABLE IF NOT EXISTS geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    have = {n: (la, lo) for n, la, lo in db.execute("SELECT name, lat, lon FROM geo")}
    s = session or requests.Session()
    for name, cc in names.items():
        if name in have:
            continue
        lat = lon = None
        try:
            r = s.get(GEO, params={"name": name, "count": 5, "language": "en"}, timeout=20)
            for hit in (r.json().get("results") or []):
                if hit.get("country_code") in cc.split(","):
                    lat, lon = hit["latitude"], hit["longitude"]
                    break
        except Exception as e:  # noqa: BLE001
            log.warning("geocode %s: %s", name, e)
        db.execute("INSERT OR REPLACE INTO geo VALUES (?,?,?)", (name, lat, lon))
        have[name] = (lat, lon)
        time.sleep(0.15)
    db.commit()
    return {k: v for k, v in have.items() if v[0] is not None}


def _txt(v) -> str:
    """Racecard fields can be text, lists or dicts - flatten to short text for storage."""
    if v is None:
        return ""
    if isinstance(v, list):
        return "; ".join(_txt(x) for x in v if x)
    if isinstance(v, dict):
        return ", ".join(f"{k}: {x}" for k, x in v.items() if x)
    return str(v)


def _town(loc: str) -> str:
    return re.split(r"[,/(]", loc or "")[0].strip()


def build(hist, do_geo: bool = True) -> str:
    db = hist.db
    db.execute("DROP TABLE IF EXISTS cardx")
    db.execute("CREATE TABLE cardx (race_id TEXT, horse_id TEXT, bookie REAL, nbooks INTEGER, mins_before REAL,"
               " wind TEXT, wind_run TEXT, new_yard INTEGER, km REAL, yard_runners INTEGER, prize REAL,"
               " medical TEXT, PRIMARY KEY (race_id, horse_id))")
    timing = Counter()
    towns, courses = {}, {}
    rows = []
    for rid, _d, rc in cards(hist):
        region = str(rc.get("region") or "").upper()
        cc = "IE" if region == "IRE" else "GB,IE"
        course = _clean(rc.get("course", ""))
        courses[course] = "IE" if region == "IRE" else "GB"
        try:
            off = datetime.fromisoformat(str(rc.get("off_dt")))
        except (TypeError, ValueError):
            off = None
        prize = _dec(re.sub(r"[^\d.]", "", str(rc.get("prize") or "")))
        yard_count = Counter(r.get("trainer_id") for r in rc.get("runners") or [])
        for rn in rc.get("runners") or []:
            prices = [(_dec(o.get("decimal")), o.get("updated")) for o in rn.get("odds") or []]
            prices = [(p, u) for p, u in prices if p]
            best = max((p for p, _u in prices), default=None)
            mins = None
            if prices and off:
                try:
                    upd = max(datetime.fromisoformat(u) for _p, u in prices if u)
                    mins = (off.replace(tzinfo=None) - upd).total_seconds() / 60
                    timing["≤15 min before off" if mins <= 15 else "15-60 min" if mins <= 60 else
                           "1-4 hours" if mins <= 240 else "4+ hours / earlier"] += 1
                except (TypeError, ValueError):
                    pass
            loc = _town(_txt(rn.get("trainer_location")))
            if loc:
                towns[loc] = cc
            rows.append((rid, rn.get("horse_id"), best, len(prices), mins, _txt(rn.get("wind_surgery")),
                         _txt(rn.get("wind_surgery_run")), int(bool(rn.get("prev_trainers"))), None,
                         yard_count.get(rn.get("trainer_id"), 0), prize, _txt(rn.get("medical"))[:200],
                         loc, course))
    geo = geocode(db, {**towns, **courses}) if do_geo else {}
    out_rows = []
    for (*vals, loc, course) in rows:
        a, b = geo.get(loc), geo.get(course)
        if a and b:
            vals[8] = round(_km(a, b))
        out_rows.append(tuple(vals))
    db.executemany("INSERT OR IGNORE INTO cardx VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", out_rows)
    db.commit()
    with_km = sum(1 for r in out_rows if r[8] is not None)
    tot = sum(timing.values()) or 1
    lines = [f"cardx: {len(out_rows)} runners · travel distance for {with_km} · geocoded {len(geo)} places",
             "when the bookie price was taken (latest 'updated' vs off time):"]
    lines += [f"  {k}: {v} ({v / tot:.0%})" for k, v in timing.most_common()]
    med = Counter(r[11].split(".")[0][:40] for r in out_rows if r[11])
    lines.append("top medical notes: " + "; ".join(f"{k} ({v})" for k, v in med.most_common(6)))
    wr = Counter(r[6] for r in out_rows if r[5])
    lines.append("wind_surgery_run values: " + ", ".join(f"{k or '-'}:{v}" for k, v in wr.most_common(6)))
    return "\n".join(lines)


def lookup(db, race_id, horse_id):
    try:
        row = db.execute("SELECT bookie, nbooks, mins_before, wind, wind_run, new_yard, km, yard_runners, prize,"
                         " medical FROM cardx WHERE race_id=? AND horse_id=?", (race_id, horse_id)).fetchone()
    except Exception:  # noqa: BLE001 - not built yet
        return None
    if not row:
        return None
    return dict(zip(["bookie", "nbooks", "mins_before", "wind", "wind_run", "new_yard", "km", "yard_runners",
                     "prize", "medical"], row))
