"""Harry 23 Dec: were the night-before prices REAL? rules --ownsp passed on the Racing API's price HISTORY for 2025, but the old value
list looked just as good on it and then lost live.

Since 15 Dec 2026 the evening job has saved the best and middle bookie price of every GB/IRE runner as it stood at that moment
(pricelog.cardpx). For the same horses at the same minute, what does the history say? And were the live prices as far from Betfair
SP as the history's? GB handicaps over jumps. Prices only: no winners and none of our own prices are looked at, so 2026 stays locked.

Written down before running: REAL if, side by side, the best price is within 5% for 85%+ of horses and the history isn't bigger by
more than 2% on average."""
from __future__ import annotations

import json
import sqlite3
import time
import zlib
from datetime import datetime, timezone

import numpy as np

from .bspguess import CAP, book
from .factors import code
from .livetest import norm
from .tenam import PAUSE, _ask, _open, _pack


def rows_to_check(db) -> list[dict]:
    """Every GB jumps handicapper saved the night before whose race has been run, with its Betfair SP if the bot stored one."""
    sp = {}
    for d, h, b in db.execute("SELECT day, horse, bsp FROM bspall WHERE bsp > 1"):
        sp[(str(d)[:10], norm(h))] = b
    out = []
    for day, rid, hid, horse, best, med, nbk, ts, typ in db.execute(
            "SELECT c.day, c.race_id, c.horse_id, c.horse, c.best, c.median, c.nbk, c.ts, ra.type FROM cardpx c JOIN races2 ra ON"
            " ra.race_id = c.race_id WHERE c.at='night' AND ra.region='GB' AND ra.hcap=1 ORDER BY c.day, c.race_id"):
        if code(str(typ or "")) in ("H", "C") and best and med:
            out.append(dict(day=str(day)[:10], race=rid, horse=hid, best=best, med=med, nbk=nbk,
                            ts=datetime.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc), bsp=sp.get((str(day)[:10], norm(horse)))))
    return out


def add_history(rows: list[dict], out_path: str, api, pause: float = PAUSE) -> None:
    con = _open(out_path)
    for i, r in enumerate(rows, 1):
        k = (r["race"], r["horse"])
        got = con.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
        if got:
            odds = json.loads(zlib.decompress(got[0]))
        else:
            began = time.time()
            odds = _ask(api, *k, pause)
            if odds == "refused":
                raise SystemExit("Racing API refused the request")
            if odds is not None:
                con.execute("INSERT OR REPLACE INTO raw10 VALUES (?,?,?)", (*k, _pack(odds)))
                con.commit()
            time.sleep(max(0.0, pause - (time.time() - began)))
        now, _first = book(odds or [], r["ts"])
        r["hbest"], r["hmed"], r["hn"] = (max(now.values()), float(np.median(list(now.values()))), len(now)) if now else (None, None, 0)
        if i % 100 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
    con.close()


def _sp_lines(rows: list[dict]) -> list[str]:
    """How far live and history prices were from SP, on whole races only."""
    by: dict = {}
    for r in rows:
        by.setdefault(r["race"], []).append(r)
    whole = [v for v in by.values() if len(v) > 1 and all(r["bsp"] and r["hbest"] for r in v)]
    if not whole:
        return ["  no whole races with a Betfair SP yet"]
    out = [f"  {len(whole)} whole races, {sum(map(len, whole))} horses (races that lost a runner are out)"]
    for lab, m, b in (("saved live", "med", "best"), ("history", "hmed", "hbest")):
        off, val, books = [], [], []
        for v in whole:
            tot = sum(1 / r[m] for r in v)
            books.append(tot)
            for r in v:
                if r[m] * tot <= 21:
                    off.append(abs(np.log(r[m] * tot / r["bsp"])))
                if r[b] <= 21:
                    val.append(min(r[b] / r["bsp"], CAP) - 1)
        out.append(f"  {lab}: middle price, margin out, typically {np.exp(np.median(off)) - 1:.0%} from SP · best price worth {np.mean(val):+.1%} against SP "
                   f"on every horse · middle prices add up to {np.median(books):.0%}")
    return out


def report(rows: list[dict]) -> str:
    if not rows:
        return "No saved night-before prices for races that have been run yet."
    ok = [r for r in rows if r.get("hbest")]
    days = sorted({r["day"] for r in rows})
    out = [f"WERE THE NIGHT-BEFORE PRICES REAL? - GB jumps handicaps, {days[0]} to {days[-1]} · what our bot saved live v what the price history "
           "says for the same horse at the same minute", f"  {len(rows)} horses on {len(days)} days saved · {len(ok)} with a history at that time · usually saved at "
           f"{sorted(r['ts'] for r in rows)[len(rows) // 2]:%H:%M} UK"]
    if len(ok) < 50:
        return "\n".join(out + ["  not enough to compare"])
    good = []
    for lab, a, h in (("BEST price", "best", "hbest"), ("MIDDLE price", "med", "hmed")):
        q = np.array([r[h] / r[a] for r in ok])
        good.append((np.mean(np.abs(q - 1) <= 0.05), q.mean() - 1))
        out.append(f"\n{lab}: the same to within 5% for {good[-1][0]:.0%} · history bigger by 5%+ {np.mean(q > 1.05):.0%}, smaller by 5%+ {np.mean(q < 0.95):.0%} · "
                   f"history {good[-1][1]:+.1%} on average · more than 25% out {np.mean(np.abs(q - 1) > 0.25):.0%}")
    out.append(f"  bookies per horse: live {np.mean([r['nbk'] for r in ok]):.0f}, history {np.mean([r['hn'] for r in ok]):.0f}")
    far = sorted(ok, key=lambda r: -abs(np.log(r["hbest"] / r["best"])))[:5]
    out.append("  furthest apart (live -> history): " + " · ".join(f"{r['best']:g} -> {r['hbest']:g}" for r in far))
    out += ["\nHOW FAR FROM BETFAIR SP? (in the 2025 test the bookies were 42% out, and the best price was worth -9% on every horse)"] + _sp_lines(ok)
    same, bias = good[0]
    out.append("\nVERDICT: " + ("REAL - the history shows the prices that were there" if same >= 0.85 and bias <= 0.02 else
                                "NOT THE SAME - the history can't be trusted for night-before bets"))
    return "\n".join(out)


def run(hist_path: str, base, api) -> str:
    db = sqlite3.connect(hist_path, timeout=60)
    rows = rows_to_check(db)
    db.close()
    print(f"  {len(rows)} horses saved live; getting their price histories (about {len(rows) * PAUSE / 60:.0f} min)", flush=True)
    add_history(rows, str(base / "odds10.sqlite"), api)
    return report(rows)
