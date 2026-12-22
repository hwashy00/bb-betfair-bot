"""Harry 22 Dec: 'need to be getting better prices consistently', Betfair only. Don't take the poor early price - ASK for a
bigger one. Put a back order up at 10am / 2 hours / 1 hour out, 10-50% above the price on offer. If Betfair later shows
that price (or bigger) before the off, somebody would have matched it. If not, take Betfair SP.

Is the price we end up with better than just taking SP on everything? The trap: orders get matched on drifters and missed
on the ones that are backed. Every jumps runner, 17 March - December 2025; 2026 locked."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from datetime import datetime, timedelta

import numpy as np

from .shorten import COMM, exchange_line, worth
from .tenam import START, UK

WHENS = (("10am", None), ("2 hours before", 120), ("1 hour before", 60))
ASKS = (0.10, 0.25, 0.50)
_TICKS = ((2, 0.01), (3, 0.02), (4, 0.05), (6, 0.1), (10, 0.2), (20, 0.5), (30, 1), (50, 2), (100, 5), (1001, 10))


def tick_up(p: float) -> float:
    """The next price Betfair allows, at or above p."""
    step = next(s for top, s in _TICKS if p < top)
    return round(np.ceil(round(p / step, 6)) * step, 2)


def orders(line: list, off: datetime) -> list:
    """Per time: (price on offer then or 0, biggest price shown between then and the scheduled off)."""
    loc = off.astimezone(UK)
    out = []
    for _lab, m in WHENS:
        w = datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK) if m is None else off - timedelta(minutes=m)
        now, top = 0.0, 0.0
        for t, p in line:
            if t <= w:
                now = p
            elif t <= off:
                top = max(top, p)
        out.append((now, max(now, top)) if now and w < off else (0.0, 0.0))
    return out


def load(hist_path: str, base) -> dict:
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = con.execute("SELECT race_id, horse_id, off, course, bsp, won FROM features WHERE date >= ? AND date < '2026-01-01'"
                       " AND bsp > 1", (START,)).fetchall()
    con.close()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    hist = sqlite3.connect(hist_path, timeout=60)
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    book: dict = {}  # races where a horse came out in the last hour: those left fall short of 100%
    for rid, p in raw.execute("SELECT race_id, ex60 FROM p10"):
        b = book.setdefault(rid, [0.0, True])
        b[0] += 1 / p if p and p > 1 else 0
        b[1] &= bool(p and p > 1)
    keep, P = [], []
    for i, r in enumerate(rows, 1):
        if i % 5000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        b = book.get(r[0])
        if b and b[1] and b[0] < 0.98:
            continue
        got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", r[:2]).fetchone()
        if not got and old:
            got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", r[:2]).fetchone()
        try:
            t = datetime.fromisoformat(str(r[2]))
        except ValueError:
            continue
        if got and t.tzinfo:
            P.append(orders(exchange_line(json.loads(zlib.decompress(got[0]))), t))
            keep.append(r)
    raw.close()
    hist.close()
    return dict(P=np.array(P, float).reshape(-1, len(WHENS), 2), bsp=np.array([r[4] for r in keep], float),
                won=np.array([r[5] == 1 for r in keep], bool), course=np.array([str(r[3]) for r in keep], object))


def report(d: dict) -> str:
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    bsp, won = d["bsp"], d["won"]

    def prof(p):
        return np.where(won, (p - 1) * (1 - COMM), -1.0)
    out = ["ASK FOR A BIGGER PRICE - every jumps runner, March-December 2025 · an order goes up above the price on offer; matched if "
           "Betfair shows that price before the off, otherwise take Betfair SP · 'worth' = the price you got against SP, after "
           "commission · late non-runners out · 20/1 or shorter when the order goes up"]
    for k, (lab, _m) in enumerate(WHENS):
        now, top = d["P"][:, k, 0], d["P"][:, k, 1]
        u = (now > 1) & (now <= 21)
        if not u.any():
            continue
        sp = worth(bsp, bsp)
        out.append(f"\n{lab.upper()} - {int(u.sum())} horses")
        out.append(f"  just take SP: worth {sp[u].mean():+.1%} · profit {prof(bsp)[u].mean():+.1%}")
        out.append(f"  take what's on offer: worth {worth(now, bsp)[u].mean():+.1%} · profit {prof(np.maximum(now, 1.01))[u].mean():+.1%}")
        for a in ASKS:
            ask = np.array([tick_up(x * (1 + a)) if ok else 2.0 for x, ok in zip(now, u)])
            hit = u & (top >= ask)
            got = np.where(hit, ask, bsp)
            w = worth(got, bsp)
            diff = w - sp
            out.append(f"  ask {a:.0%} more: matched {hit.sum() / u.sum():.0%} (those were worth {w[hit].mean() if hit.any() else 0:+.1%}) · "
                       f"with SP on the rest: worth {w[u].mean():+.1%} · profit {prof(got)[u].mean():+.1%}\n"
                       f"     better than SP by: test tracks {diff[u & ~held].mean():+.1%}, held-back {diff[u & held].mean():+.1%}")
    return "\n".join(out)
