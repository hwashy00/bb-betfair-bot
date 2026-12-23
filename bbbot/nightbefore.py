"""Harry 23 Dec: 'can you get night before prices?' The stored histories hold every Betfair change with its time. How early
do they start, do whole races have a price the night before, and what was it worth against Betfair SP? Handicap hurdles at
Newton Abbot, Bangor, Stratford and Taunton, 17 March - December 2025 (2026 locked)."""
from __future__ import annotations

import json
import sqlite3
import zlib
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

from .deepdive import END, FOUR
from .shorten import bookies_at, exchange_line, worth
from .tenam import START, UK
from .winners import load as load_rows

WHEN = (("6pm the night before", (-1, 18)), ("9pm the night before", (-1, 21)), ("8am", (0, 8)), ("10am", (0, 10)), ("2 hours before", None))


def moments(off: datetime) -> list:
    loc = off.astimezone(UK)
    out = []
    for _lab, w in WHEN:
        if w is None:
            out.append(off - timedelta(hours=2))
        else:
            d = loc.date() + timedelta(days=w[0])
            out.append(datetime(d.year, d.month, d.day, w[1], tzinfo=UK))
    return out


def load(hist_path: str, base) -> list[dict]:
    rows = [r for r in load_rows(str(base / "features.sqlite"), "2025", FOUR) if START <= str(r["date"])[:10] < END]
    o, db = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60), sqlite3.connect(hist_path, timeout=60)
    old = db.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    out = []
    for r in rows:
        k = (r["race_id"], r["horse_id"])
        got = o.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
        if not got and old:
            got = db.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", k).fetchone()
        off = datetime.fromisoformat(str(r["off"]))
        odds = json.loads(zlib.decompress(got[0])) if got else []
        line = exchange_line(odds)
        ws = moments(off)
        out.append(dict(race=r["race_id"], bsp=r["bsp"] or 0, first=(off - line[0][0]).total_seconds() / 3600 if line else None,
                        ex=[next((p for t, p in reversed(line) if t <= w), 0.0) for w in ws], bk=[b for b, _a in bookies_at(odds, ws)]))
    o.close()
    db.close()
    return out


def report(rows: list[dict]) -> str:
    if not rows:
        return "No runners found."
    first = np.array([r["first"] for r in rows if r["first"] is not None])
    by = defaultdict(list)
    for r in rows:
        by[r["race"]].append(r)
    out = [f"NIGHT-BEFORE PRICES - handicap hurdles at {', '.join(FOUR)}, 2025 · {len(by)} races, {len(rows)} runners",
           f"  first Betfair price on file: usually {np.median(first):.0f} hours before the off (earliest tenth {np.percentile(first, 90):.0f}h, "
           f"latest tenth {np.percentile(first, 10):.0f}h)" if len(first) else "  no Betfair prices on file",
           "\nTHEN, if every runner in the race was priced · book = all the prices added up (100% is fair, higher is worse) · "
           "value = against Betfair SP after commission (over 0 = a good bet)"]
    for key, who in (("ex", "BETFAIR"), ("bk", "BEST BOOKIE (for comparison: you can't bet these)")):
        out.append(f"\n{who}")
        for k, (lab, _w) in enumerate(WHEN):
            whole = [v for v in by.values() if all(r[key][k] > 1 for r in v)]
            n = np.mean([r[key][k] > 1 for r in rows])
            line = f"  {lab}: {n:.0%} of runners priced · {len(whole)} of {len(by)} whole races"
            g = [r for v in whole for r in v if r["bsp"] > 1]
            if len(whole) >= 5:
                p, s = np.array([r[key][k] for r in g]), np.array([r["bsp"] for r in g])
                line += f" · book {np.median([sum(1 / r[key][k] for r in v) for v in whole]):.0%} · bigger than SP {np.mean(p > s):.0%} · value {worth(p, s).mean():+.0%}"
                m = p <= 21
                line += f" (20/1 or shorter {worth(p[m], s[m]).mean():+.0%})" if m.any() else ""
            out.append(line)
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    return report(load(hist_path, base))
