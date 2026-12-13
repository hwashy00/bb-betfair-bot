"""Racing API runner odds with full bookmaker price history (Pro, history from 2025-03-17).
Fetched for every core-angle horse plus a 1-in-15 sample of other NH runners as a baseline.
Test: ROI taking the BEST bookie price at first show / 10am / 60 / 30 / 10 min before the off,
with and without Best Odds Guaranteed (BOG = max(price taken, SP)), vs BSP."""
from __future__ import annotations

import json
import logging
import time
import zlib
import zlib as _z
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .history import is_exchange

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
START = "2025-03-17"
CORE = "CORE: on win mark, poor lately, conditions ok"


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS odds_raw (race_id TEXT, horse_id TEXT, grp TEXT, raw BLOB,"
               " PRIMARY KEY (race_id, horse_id))")
    db.commit()


def _group(f: dict, race_id: str, horse_id: str) -> str | None:
    if f.get(CORE) == "yes":
        return "core*" if f.get("CORE yes × class") in ("Class 4", "Ireland") else "core"
    return "sample" if _z.crc32(f"{race_id}{horse_id}".encode()) % 15 == 0 else None


def _flat_group(race_id: str, horse_id: str, every: int) -> str | None:
    """Flat/AW: a random 1-in-`every` sample of all runners (random = fair for testing)."""
    return "flat" if _z.crc32(f"{race_id}{horse_id}".encode()) % every == 0 else None


def download(hist, api, flat: bool = False, every: int = 3) -> int:
    """NH: core-angle horses + 1-in-15 sample. flat=True: a random 1-in-`every` sample of Flat/AW runners."""
    from .factors import target_rows
    db = hist.db
    _ensure(db)
    have = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM odds_raw")}
    todo = []
    rows = target_rows(hist, since=START, with_row=True, codes="F" if flat else "HCB")
    for f, _bsp, _won, _day, _c, rid, r in rows:
        if r["date"] < START or (rid, r["horse_id"]) in have:
            continue
        g = _flat_group(rid, r["horse_id"], every) if flat else _group(f, rid, r["horse_id"])
        if g:
            todo.append((rid, r["horse_id"], g))
    log.info("odds: %d stored, %d to fetch", len(have), len(todo))
    t0 = time.time()
    got = 0
    for i, (rid, hid, g) in enumerate(todo, 1):
        try:
            data = api._get(f"/v1/odds/{rid}/{hid}")
        except RuntimeError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                raise SystemExit(f"Racing API refused ({str(e)[:60]})")
            continue
        blob = zlib.compress(json.dumps(data.get("odds") or [], separators=(",", ":")).encode())
        _retry(db.execute, "INSERT OR REPLACE INTO odds_raw VALUES (?,?,?,?)", (rid, hid, g, blob))
        got += 1
        if i % 200 == 0:
            _retry(db.commit)
            rate = i / (time.time() - t0)
            log.info("odds: %d/%d (~%.0f min left)", i, len(todo), (len(todo) - i) / rate / 60)
    _retry(db.commit)
    return got


def _retry(fn, *a):
    from .oldraces import _retry as r
    return r(fn, *a)


def _dec(x):
    try:
        v = float(x)
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def price_at(odds: list, when: datetime) -> float | None:
    """Best bookie price available at `when` (each bookie's latest change at or before it)."""
    best = None
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        cands = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p and t <= when:
                cands.append((t, p))
        if cands:
            p = max(cands)[1]
            best = p if best is None or p > best else best
    return best


def first_show_median(odds: list) -> float | None:
    """The MEDIAN of each bookie's first price - the market's consensus, not one generous outlier."""
    firsts = []
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        hs = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p:
                hs.append((t, p))
        if hs:
            firsts.append(min(hs)[1])
    if not firsts:
        return None
    firsts.sort()
    k = len(firsts)
    return firsts[k // 2] if k % 2 else (firsts[k // 2 - 1] + firsts[k // 2]) / 2


def first_show(odds: list) -> tuple[float | None, datetime | None]:
    best, at = None, None
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        hs = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p:
                hs.append((t, p))
        if hs:
            t, p = min(hs)
            if best is None or p > best:
                best, at = p, t
    return best, at


def test(hist, commission: float = 0.02) -> str:
    from .history import stats
    db = hist.db
    _ensure(db)
    meta = {}
    from .factors import _class_band
    for rid, hid, off, bsp, pos, sp, cls, region in db.execute(
            "SELECT r.race_id, r.horse_id, ra.off, r.bsp, r.pos, r.sp, ra.cls, ra.region FROM runs r"
            " JOIN races2 ra USING(race_id) WHERE ra.date >= ?", (START,)):
        band = _class_band(cls)
        if band == "?" and region == "IRE":
            band = "Ireland"
        meta[(rid, hid)] = (off, bsp, pos == 1, sp, band)
    groups: dict[str, dict[str, list]] = {}
    for rid, hid, grp, raw in db.execute("SELECT race_id, horse_id, grp, raw FROM odds_raw"):
        m = meta.get((rid, hid))
        if not m or not m[1]:
            continue
        off_s, bsp, won, sp, band = m
        try:
            off = datetime.fromisoformat(off_s)
        except (TypeError, ValueError):
            continue
        odds = json.loads(zlib.decompress(raw))
        local = off.astimezone(UK)
        snaps = {"first show": first_show(odds)[0],
                 "10am": price_at(odds, datetime(local.year, local.month, local.day, 10, tzinfo=UK)),
                 "60 min before": price_at(odds, off - timedelta(minutes=60)),
                 "30 min before": price_at(odds, off - timedelta(minutes=30)),
                 "10 min before": price_at(odds, off - timedelta(minutes=10))}
        labels = {"core": ["CORE angle"], "core*": ["CORE angle", "CORE ⭐ Class 4 / Ireland"],
                  "sample": ["baseline sample (other runners)"]}[grp]
        if grp != "sample":
            labels.append(f"CORE × {band}")
        for lab in labels:
            g = groups.setdefault(lab, {})
            g.setdefault("BSP", []).append({"bsp": bsp, "won": won})
            for k, p in snaps.items():
                if p:
                    g.setdefault(k, []).append({"p": p, "won": won, "sp": sp, "bsp": bsp})
    if not groups:
        return "No odds history yet - run oddsdl first."
    out = ["EARLY BOOKIE PRICE vs BSP (best price across bookies; BOG = paid the bigger of that price and SP)",
           "ROI per £1, prices over 50 ignored. 'drifted' = SP ended bigger than the price taken.", ""]
    order = ["CORE ⭐ Class 4 / Ireland", "CORE angle"] + [f"CORE × {b}" for b in
                                                          ("Class 1-2", "Class 3", "Class 4", "Class 5-7", "Ireland")]
    for lab in order + ["baseline sample (other runners)"]:
        g = groups.get(lab)
        if not g:
            continue
        s = stats(g["BSP"])
        out.append(f"{lab}\n  at BSP (2% comm)   n{s['n']:<5} ROI {s['roi']:+.1%}")
        for k in ("first show", "10am", "60 min before", "30 min before", "10 min before"):
            rs = [r for r in g.get(k, []) if r["p"] <= 50]
            if not rs:
                continue
            roi = sum((r["p"] - 1) if r["won"] else -1 for r in rs) / len(rs)
            bog = [r for r in rs if r["sp"]]
            roi_bog = sum((max(r["p"], r["sp"]) - 1) if r["won"] else -1 for r in bog) / max(len(bog), 1)
            drift = sum(1 for r in bog if r["sp"] > r["p"]) / max(len(bog), 1)
            out.append(f"  {k:17}  n{len(rs):<5} ROI {roi:+.1%} · with BOG {roi_bog:+.1%} · drifted {drift:.0%}")
        out.append("")
    return "\n".join(out)
