"""Betfair historic data (BASIC, free): last traded price every minute for every GB/IE WIN market.
For each runner we keep the exchange price at 10:00 UK on race day and at 60 / 30 / 10 minutes before the off,
plus how stale that price was, and BSP. Used to test "take the early price vs wait for BSP"."""
from __future__ import annotations

import bz2
import json
import logging
import os
import re
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
SNAPS = ("p10am", "p60", "p30", "p10")


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS bfhist (market_id TEXT, sel INTEGER, day TEXT, venue TEXT, off TEXT,"
               " name TEXT, bsp REAL, won INTEGER, p10am REAL, a10am REAL, p60 REAL, a60 REAL, p30 REAL, a30 REAL,"
               " p10 REAL, a10 REAL, PRIMARY KEY (market_id, sel))")
    db.execute("CREATE TABLE IF NOT EXISTS bfhist_files (path TEXT PRIMARY KEY)")
    db.commit()


def parse(lines) -> list[tuple]:
    """Stream-file lines -> one row per runner (prices at the 4 snapshot times + staleness in minutes)."""
    defn: dict = {}
    mid = None
    ticks: dict[int, list] = {}
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            if mc.get("marketDefinition"):
                defn = mc["marketDefinition"]
            for rc in mc.get("rc") or []:
                if "ltp" in rc and pt:
                    ticks.setdefault(rc["id"], []).append((pt, rc["ltp"]))
    if not defn or defn.get("marketType") != "WIN" or not mid:
        return []
    try:
        off = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return []
    local = off.astimezone(UK)
    ten = datetime(local.year, local.month, local.day, 10, 0, tzinfo=UK)
    targets = {"p10am": ten, "p60": off - timedelta(minutes=60), "p30": off - timedelta(minutes=30),
               "p10": off - timedelta(minutes=10)}
    rows = []
    for r in defn.get("runners") or []:
        if r.get("status") == "REMOVED":  # non-runner: kept (won = -1, no prices) for the pace-change test
            rows.append((mid, r.get("id"), local.date().isoformat(), defn.get("venue") or "", r.get("name") or "",
                         None, -1, late_by, *([None] * (2 * len(LATE) + 2))))
            continue
        tk = ticks.get(r.get("id"), [])
        snap = []
        for k in SNAPS:
            ms = targets[k].timestamp() * 1000
            before = [(t, p) for t, p in tk if t <= ms]
            if before and targets[k] < off:
                t, p = before[-1]
                snap += [p, round((ms - t) / 60000, 1)]
            else:
                snap += [None, None]
        rows.append((mid, r.get("id"), local.date().isoformat(), defn.get("venue") or "", off.isoformat(),
                     r.get("name") or "", _num(r.get("bsp")), int(r.get("status") == "WINNER"), *snap))
    return rows


LATE = (10, 5, 4, 3, 2, 1)  # minutes before the ACTUAL off (when Betfair turned the market in-play)


def _ensure_late(db) -> None:
    cols = ", ".join(f"p{m} REAL, a{m} REAL" for m in LATE)
    db.execute("CREATE TABLE IF NOT EXISTS bflate (market_id TEXT, sel INTEGER, day TEXT, venue TEXT, name TEXT,"
               f" bsp REAL, won INTEGER, late_by REAL, {cols}, plast REAL, alast REAL, PRIMARY KEY (market_id, sel))")
    db.execute("CREATE TABLE IF NOT EXISTS bflate_files (path TEXT PRIMARY KEY)")
    db.commit()


def parse_late(lines) -> list[tuple]:
    """Stream-file lines -> one row per runner: last traded price 10, 5, 4, 3, 2 and 1 minute before the race
    actually went in-play, and the very last price before it did (+ minutes since that trade). late_by = how
    many minutes after the scheduled time the race really started."""
    defn: dict = {}
    mid = None
    ticks: dict[int, list] = {}
    inplay = None
    for line in lines:
        msg = json.loads(line)
        pt = msg.get("pt")
        for mc in msg.get("mc") or []:
            mid = mc.get("id", mid)
            d = mc.get("marketDefinition")
            if d:
                if d.get("inPlay") and inplay is None and pt:
                    inplay = pt
                if not d.get("inPlay") or not defn:
                    defn = d
                else:  # keep runners' final status/BSP from the later definitions
                    defn = {**defn, "runners": d.get("runners") or defn.get("runners")}
            if inplay is None:
                for rc in mc.get("rc") or []:
                    if "ltp" in rc and pt:
                        ticks.setdefault(rc["id"], []).append((pt, rc["ltp"]))
    if not defn or defn.get("marketType") != "WIN" or not mid:
        return []
    try:
        sched = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return []
    off_ms = inplay or sched.timestamp() * 1000
    late_by = round((off_ms - sched.timestamp() * 1000) / 60000, 1) if inplay else None
    local = sched.astimezone(UK)
    rows = []
    for r in defn.get("runners") or []:
        if r.get("status") == "REMOVED":  # non-runner: kept (won = -1, no prices) for the pace-change test
            rows.append((mid, r.get("id"), local.date().isoformat(), defn.get("venue") or "", r.get("name") or "",
                         None, -1, late_by, *([None] * (2 * len(LATE) + 2))))
            continue
        tk = ticks.get(r.get("id"), [])
        snap = []
        for m in LATE:
            ms = off_ms - m * 60000
            before = [(t, p) for t, p in tk if t <= ms]
            snap += [before[-1][1], round((ms - before[-1][0]) / 60000, 1)] if before else [None, None]
        last = [(t, p) for t, p in tk if t < off_ms]
        snap += [last[-1][1], round((off_ms - last[-1][0]) / 60000, 1)] if last else [None, None]
        rows.append((mid, r.get("id"), local.date().isoformat(), defn.get("venue") or "", r.get("name") or "",
                     _num(r.get("bsp")), int(r.get("status") == "WINNER"), late_by, *snap))
    return rows


def _num(x):
    """BSP as a real number, or None (Betfair sometimes writes "NaN" / "Infinity")."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def download(hist, bf, start: date, end: date, late: bool = False) -> int:
    """Fetch the BASIC files month by month (resumable), parse them, keep only the compact rows.
    late=True: the last-10-minutes version (table bflate), a separate pass over the same files."""
    db = hist.db
    _ensure(db)
    _ensure_late(db)
    table, files_t, parser = ("bflate", "bflate_files", parse_late) if late else ("bfhist", "bfhist_files", parse)
    ncols = 10 + 2 * len(LATE) if late else 16  # 8 info + 2 per snapshot + last price/age
    done = {p for (p,) in db.execute(f"SELECT path FROM {files_t}")}
    tmp = tempfile.mkdtemp(prefix="bfhist")
    n = 0
    m = date(start.year, start.month, 1)
    while m <= end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        last = min(end, nxt - timedelta(days=1))
        try:
            files = bf.client.historic.get_file_list(
                "Horse Racing", "Basic Plan", str(m.day), str(m.month), str(m.year),
                str(last.day), str(last.month), str(last.year),
                market_types_collection=["WIN"], countries_collection=["GB", "IE"], file_type_collection=["M"])
        except Exception as e:  # noqa: BLE001
            log.warning("bfhist file list %s: %s", m, str(e)[:200])
            files = []
        todo = [f for f in files if f not in done]
        log.info("%s %s: %d files (%d new)", table, m.strftime("%Y-%m"), len(files), len(todo))
        for i, path in enumerate(todo, 1):
            try:
                local = bf.client.historic.download_file(path, store_directory=tmp)
                with bz2.open(local, "rt") as fh:
                    rows = parser(fh)
                os.remove(local)
            except Exception as e:  # noqa: BLE001
                log.warning("bfhist %s: %s", path[-40:], str(e)[:120])
                continue
            def write(rows=rows, path=path):
                db.executemany(f"INSERT OR REPLACE INTO {table} VALUES ({','.join('?' * ncols)})", rows)
                db.execute(f"INSERT OR IGNORE INTO {files_t} VALUES (?)", (path,))
            _retry(write)
            n += 1
            if i % 200 == 0:
                _retry(db.commit)
                log.info("bfhist %s: %d/%d", m.strftime("%Y-%m"), i, len(todo))
                bf.keep_alive()
        _retry(db.commit)
        m = nxt
    return n


def _retry(fn, *a):
    from .oldraces import _retry as r
    return r(fn, *a)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)|^\d+\.\s*", "", (s or "").lower()))


def early_test(hist) -> str:
    """Core-angle horses (and everyone, as a baseline): ROI taking the exchange price at 10am / 60 / 30 / 10 min
    before the off vs BSP. Only counts a snapshot price if something traded within 30 min of it."""
    from .courses import _clean
    from .factors import target_rows
    from .history import stats

    db = hist.db
    idx = {}
    for day, venue, name, bsp, won, *snap in db.execute(
            "SELECT day, venue, name, bsp, won, p10am, a10am, p60, a60, p30, a30, p10, a10 FROM bfhist"):
        idx[(day, _norm(venue), _norm(name))] = (_num(bsp), won, snap)
    if not idx:
        return "No Betfair history yet - run bfhistdl first."
    groups: dict[str, dict[str, list]] = {}
    matched = total = 0
    for f, bsp, won, day, c, rid, r in target_rows(hist, since="2024-01-01", with_row=True):
        total += 1
        hit = idx.get((day, _norm(_clean(r["course"] or "")), _norm(r["horse"] or "")))
        if not hit:
            continue
        matched += 1
        bsp_bf, won_bf, snap = hit
        labels = ["all runners"]
        if f.get("CORE: on win mark, poor lately, conditions ok") == "yes":
            labels.append("CORE angle")
            if f.get("CORE yes × class") in ("Class 4", "Ireland"):
                labels.append("CORE ⭐ (Class 4 / Ireland)")
        for lab in labels:
            g = groups.setdefault(lab, {k: [] for k in ("bsp",) + SNAPS})
            g["bsp"].append({"bsp": bsp_bf or bsp, "won": won_bf})
            for i, k in enumerate(SNAPS):
                p, age = snap[2 * i], snap[2 * i + 1]
                if p and age is not None and age <= 30:
                    g[k].append({"bsp": p, "won": won_bf, "ref": bsp_bf or bsp})
    out = [f"EARLY PRICE vs BSP · matched {matched} of {total} NH runs to Betfair history",
           "ROI backing every runner at that price (2% commission, prices >50 ignored); "
           "'shorter' = BSP ended up shorter than the price you took", ""]
    for lab in ("CORE ⭐ (Class 4 / Ireland)", "CORE angle", "all runners"):
        g = groups.get(lab)
        if not g:
            continue
        out.append(lab)
        s = stats(g["bsp"])
        out.append(f"  at BSP          n{s['n']:<6} A/E {s['ae']:.2f} ROI {s['roi']:+.1%}")
        for k, label in zip(SNAPS, ("10am", "60 min before", "30 min before", "10 min before")):
            rows = g[k]
            if not rows:
                continue
            s = stats(rows)
            sh = sum(1 for r in rows if r["ref"] and r["ref"] < r["bsp"]) / len(rows)
            out.append(f"  at {label:13} n{s['n']:<6} ROI {s['roi']:+.1%} · BSP shorter {sh:.0%}")
        out.append("")
    return "\n".join(out)
