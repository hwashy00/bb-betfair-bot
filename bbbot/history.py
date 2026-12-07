"""Racing backtests against Betfair SP on 12 months of UK/IRE results from The Racing API (Standard plan).

  download: one date at a time, raw race JSON into history.sqlite (stays on the server)
  backtest: every runner's running style from its PREVIOUS runs only (no peeking at the race itself),
            then ROI backing at BSP (2% commission on winnings) and A/E (wins / BSP-implied wins),
            split by style x race type / going / distance / field size / course.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections import defaultdict
from datetime import date, timedelta

from .pace import RacingApi, style_of_comment

log = logging.getLogger(__name__)


class History:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, n INTEGER)")
        self.db.commit()

    def download(self, api: RacingApi, days: int = 365, regions=("gb", "ire")) -> int:
        today = date.today()
        got = 0
        done = {r[0] for r in self.db.execute("SELECT day FROM days")}
        for i in range(days, 0, -1):
            d = (today - timedelta(days=i)).isoformat()
            if d in done:
                continue
            n, skip = 0, 0
            while True:
                data = api._get("/v1/results", start_date=d, end_date=d, region=list(regions), limit=100, skip=skip)
                races = data.get("results") or []
                for rc in races:
                    rid = str(rc.get("race_id") or f"{d}-{rc.get('course')}-{rc.get('off') or rc.get('time')}")
                    self.db.execute("INSERT OR REPLACE INTO races VALUES (?,?,?)", (rid, d, json.dumps(rc)))
                n += len(races)
                if len(races) < 100:
                    break
                skip += 100
            self.db.execute("INSERT OR REPLACE INTO days VALUES (?,?)", (d, n))
            self.db.commit()
            got += n
            if i % 30 == 0:
                log.info("history: up to %s, %d races so far", d, got)
        return got

    def races(self):
        for day, raw in self.db.execute("SELECT day, raw FROM races ORDER BY day, race_id"):
            yield day, json.loads(raw)


def _f(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _won(pos) -> bool:
    return str(pos).strip() == "1"


def _dist_bucket(rc) -> str:
    y = _f(rc.get("dist_y"))
    f = _f(rc.get("dist_f")) if y is None else y / 220
    if f is None:
        return "?"
    return "5-6f" if f < 6.5 else "7-8f" if f < 8.5 else "9-12f" if f < 12.5 else "13-20f" if f < 20.5 else "20f+"


def _going(g: str) -> str:
    g = (g or "").lower()
    if "heavy" in g or "soft" in g:
        return "soft/heavy"
    if "firm" in g or "fast" in g:
        return "firm/fast"
    if "standard" in g or "slow" in g:
        return "AW"
    return "good" if "good" in g else (g or "?")


def runner_rows(hist: History):
    """One row per runner with a BSP, style from its previous runs (chronological, no lookahead)."""
    past: dict[str, list[str]] = defaultdict(list)  # horse_id -> styles of earlier runs, newest last
    for day, rc in hist.races():
        runners = rc.get("runners") or []
        field = len(runners)
        rtype = str(rc.get("type") or "?")
        for rn in runners:
            hid = rn.get("horse_id")
            prev = [s for s in past.get(hid, [])[-6:]]
            style = None
            if len(prev) >= 2:
                avg = sum({"F": 1, "P": 2, "M": 3, "H": 4}[s] for s in prev) / len(prev)
                style = "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
            bsp = _f(rn.get("bsp"))
            if bsp:
                yield {
                    "day": day, "course": rc.get("course", "?"), "type": rtype, "going": _going(rc.get("going")),
                    "dist": _dist_bucket(rc), "field": "2-7" if field <= 7 else "8-11" if field <= 11 else "12+",
                    "style": style or "?", "bsp": bsp, "won": _won(rn.get("position")),
                }
        for rn in runners:  # learn from this race AFTER using it
            st = style_of_comment(rn.get("comment") or "")
            if st and rn.get("horse_id"):
                past[rn["horse_id"]].append(st)


def summarise(rows: list[dict], key, commission: float = 0.02, min_n: int = 300) -> list[tuple]:
    """[(group, n, wins, ROI at BSP, A/E)] best first."""
    g: dict = defaultdict(lambda: [0, 0, 0.0, 0.0])
    for r in rows:
        k = key(r)
        if k is None:
            continue
        s = g[k]
        s[0] += 1
        s[1] += r["won"]
        s[2] += (r["bsp"] - 1) * (1 - commission) if r["won"] else -1.0
        s[3] += 1 / r["bsp"]
    out = [(k, n, w, pl / n, (w / e) if e else 0) for k, (n, w, pl, e) in g.items() if n >= min_n]
    return sorted(out, key=lambda t: -t[3])


def report(hist: History, min_n: int = 300) -> str:
    rows = list(runner_rows(hist))
    lines = [f"{len(rows):,} runners with BSP · {len({r['day'] for r in rows})} days",
             "ROI = backing every runner at BSP, after 2% commission. A/E > 1 = beats the market."]

    def block(title, key, top=12):
        res = summarise(rows, key, min_n=min_n)
        if not res:
            return
        lines.append(f"\n== {title} ==")
        for k, n, w, roi, ae in res[:top]:
            label = " · ".join(map(str, k)) if isinstance(k, tuple) else str(k)
            lines.append(f"{label[:44]:44} n={n:6,} win {w / n * 100:4.1f}%  ROI {roi * 100:+6.1f}%  A/E {ae:.2f}")
        if len(res) > top:
            lines.append("  ... worst:")
            for k, n, w, roi, ae in res[-3:]:
                label = " · ".join(map(str, k)) if isinstance(k, tuple) else str(k)
                lines.append(f"{label[:44]:44} n={n:6,} win {w / n * 100:4.1f}%  ROI {roi * 100:+6.1f}%  A/E {ae:.2f}")

    block("by running style", lambda r: r["style"])
    block("style x race type", lambda r: (r["style"], r["type"]))
    block("style x going", lambda r: (r["style"], r["going"]))
    block("style x distance", lambda r: (r["style"], r["dist"]))
    block("style x field size", lambda r: (r["style"], r["field"]))
    block("front-runners by course", lambda r: r["course"] if r["style"] == "F" else None, top=10)
    block("hold-up horses by course", lambda r: r["course"] if r["style"] == "H" else None, top=10)
    block("price band", lambda r: "<3" if r["bsp"] < 3 else "3-6" if r["bsp"] < 6 else "6-12" if r["bsp"] < 12
          else "12-25" if r["bsp"] < 25 else "25+")
    return "\n".join(lines)
