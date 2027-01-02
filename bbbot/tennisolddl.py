"""Pinnacle's old ITF prices, 2024 and 2025, from SportsAPI365. Harry, 2 Jan 2027: 'Can we download ITF 2024 - 2026, leaving 2026'.

2026 isn't touched here: OddsPapi has it free (`tennisop --closing`) and it's the year kept back. Only COUNTS are printed, never a price.

  python -m bbbot tennisop --old --itf                 up to 7,000 calls (the trial has 10,000), then it stops. Run it again to carry on.
  python -m bbbot tennisop --old --itf --calls=190000  once the $29 month is paid for (200,000 calls)

1. Checks WHICH PLAYER EACH PRICE BELONGS TO on 80 main-tour matches whose Pinnacle closing price we hold: the archive had them the other way round on 52 of 121. The rule: the price
   order follows the player order in the match key the archive answers with. MARK: right on 95% of at least 40 matches that aren't near 50-50. If it fails nothing is lost, the raw order is kept.
2. Lists every singles match of 2024 and 2025 (one call per tour per day, about 1,460) with its result.
3. Looks up the ITF ones, one call each, in a shuffled order, so that whatever we stop at is a fair sample of both years.

tennisold.sqlite: ol_match = every match, ol_px = every Pinnacle price of every market as stored: [key it came under, market, line, od1, od2, unix time]."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
import zlib
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import tennisold as t

START, END = date(2024, 1, 1), date(2025, 12, 31)
CALLS, CHECK = 7000, 80
ITF = re.compile(r"\bitf\b|\bfutures?\b|\b[mw] ?-?\d{2,3}\b|\$ ?\d+|\b\d{2,3}[, ]?0?0?0? ?k\b|\b\d{2},?000\b", re.I)
CHALL = re.compile(r"challenger|\bch\b|\bwta\b|\b125k?\b", re.I)


class Paced(t.Client):
    """Spaces calls out from start to start, and never makes more than it's allowed."""

    def __init__(self, key: str, limit: int, gap: float = 0.28, sleep=time.sleep):
        super().__init__(key, 0, sleep)
        self.every, self.limit, self.last = gap, limit, 0.0

    def get(self, path, **q):
        if self.used >= self.limit:
            raise Full()
        self.sleep(max(0.0, self.last + self.every - time.monotonic()))
        self.last = time.monotonic()
        return super().get(path, **q)


class Full(Exception):
    """Reached the number of calls we said we'd use."""


def connect(path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=120)
    db.execute("CREATE TABLE IF NOT EXISTS ol_day (tour TEXT, day TEXT, n INTEGER, PRIMARY KEY (tour, day))")
    db.execute("""CREATE TABLE IF NOT EXISTS ol_match (key TEXT PRIMARY KEY, day TEXT, start TEXT, tour TEXT, level TEXT, event TEXT, winner TEXT, loser TEXT, winner_id TEXT, loser_id TEXT,
                  score TEXT, ended TEXT, best_of INTEGER, flagged INTEGER, ord TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS ol_px (key TEXT PRIMARY KEY, asked TEXT, answered TEXT, n INTEGER, px BLOB)")
    db.commit()
    return db


def kind(m: dict) -> str | None:
    """'ITF', 'Challenger', 'not sure' or 'main tour'; None = not wanted (team events)."""
    try:
        r = int((m.get("tournament") or {}).get("rankId"))
    except (TypeError, ValueError):
        return None
    name = str((m.get("tournament") or {}).get("name") or "")
    if r == 0:
        return "ITF"
    if r == 1:
        return "Challenger" if CHALL.search(name) else "ITF" if ITF.search(name) else "not sure"
    return "main tour" if r in t.LEVELS else None


def pinnacle(ans: dict, asked: str) -> list[list]:
    """Every Pinnacle price: [key, market, line, od1, od2, time]. Some answers have an extra layer, one per match key."""
    res, top = ans.get("result"), str((ans.get("meta") or {}).get("matchKey") or asked)
    out: list = []

    def books(market, bs, key):
        for b, qs in bs.items():
            if "pinnacle" in str(b).lower() and isinstance(qs, list):
                out.extend([key, str(market), q.get("line"), t._f(q.get("od1")), t._f(q.get("od2")), int(q.get("addTime") or 0)] for q in qs if t._f(q.get("od1")) and t._f(q.get("od2")))
    for k, v in (res.items() if isinstance(res, dict) else ()):
        if not isinstance(v, dict):
            continue
        if re.fullmatch(r"\d+-\d+-\d+-\d+", str(k)):
            for mk, bs in v.items():
                if isinstance(bs, dict):
                    books(mk, bs, str(k))
        else:
            books(k, v, top)
    return sorted(out, key=lambda q: q[5])


def winner(px: list) -> list:
    return [q for q in px if "result" in q[1].lower() or "winner" in q[1].lower()]


def turned(key: str, winner_id, loser_id) -> bool | None:
    """Is od1 the LOSER's price? By the player order in the key the price came under. None = can't tell."""
    a = key.split("-")[:2]
    return False if a == [str(winner_id), str(loser_id)] else True if a == [str(loser_id), str(winner_id)] else None


def lines(px: list) -> set:
    return {float(q[2]) for q in px if "over" in q[1].lower() and re.fullmatch(r"\d+(\.\d+)?", str(q[2]))}


def ids(m: dict) -> tuple:
    return tuple(str(m.get(f"{p}Id") or (m.get(p) or {}).get("id") or "") for p in ("player1", "player2"))


def put(db, m: dict, day: date, tour: str, lv: str) -> None:
    k, tn = str(m.get("matchKey") or ""), m.get("tournament") or {}
    if k:
        (w, lo), (wi, li) = t.names(m), ids(m)
        db.execute("INSERT OR REPLACE INTO ol_match VALUES (" + ",".join("?" * 15) + ")", (k, day.isoformat(), str(m.get("date") or ""), tour, lv, str(tn.get("name") or ""), w, lo, wi, li,
                   str(m.get("result") or ""), str(m.get("result_type") or ""), m.get("best_of"), int(bool(m.get("oddsAvailable"))), hashlib.md5(k.encode()).hexdigest()))


def look(db, c, key: str, year: int) -> list:
    a = c.get("/extend/api/historical-odds/history", match_key=key, year=year)
    px = pinnacle(a, key)
    meta = a.get("meta") or {}
    db.execute("INSERT OR REPLACE INTO ol_px VALUES (?,?,?,?,?)", (key, str(meta.get("queryMatchKey") or ""), str(meta.get("matchKey") or ""), len(px), zlib.compress(json.dumps(px).encode())))
    return px


def px_of(db, key: str) -> list:
    return json.loads(zlib.decompress(db.execute("SELECT px FROM ol_px WHERE key = ?", (key,)).fetchone()[0]))


def which_way(db, base: Path) -> str:
    """The rule for whose price is whose, against the closing prices we hold."""
    held, _bf = t.known(base)
    right = wrong = unsure = flipped = close = 0
    for key, day, w, lo, wi, li in db.execute("SELECT m.key, day, winner, loser, winner_id, loser_id FROM ol_match m JOIN ol_px p ON p.key = m.key WHERE level = 'main tour' AND n > 0"):
        pr, qs = t.find(held, dict(player1=dict(name=w), player2=dict(name=lo)), date.fromisoformat(day)), winner(px_of(db, key))
        if not pr or not qs:
            continue
        p = t.chance(*pr)
        if abs(p - .5) < .05:
            close += 1
            continue
        tw, q = turned(qs[-1][0], wi, li), t.chance(qs[-1][3], qs[-1][4])
        if tw is None:
            unsure += 1
            continue
        flipped += tw
        ok = abs((1 - q if tw else q) - p) < abs((q if tw else 1 - q) - p)
        right, wrong = right + ok, wrong + (not ok)
    n = right + wrong + unsure
    return (f"WHOSE PRICE IS WHOSE: right on {right} of {n} main-tour matches ({flipped} were the other way round, {unsure} couldn't tell, {close} too near 50-50 to use)\n  "
            + ("TOO FEW TO SAY" if n < 40 else "THE RULE WORKS" if right / n >= .95 else "THE RULE FAILS, prices can't be used until it's sorted"))


def count(db, base: Path) -> str:
    out = ["PINNACLE'S OLD ITF PRICES, singles, 2024 and 2025 (counts only)"]
    left = 0
    for y in ("2024", "2025"):
        n, fl = db.execute("SELECT COUNT(*), COALESCE(SUM(flagged), 0) FROM ol_match WHERE level = 'ITF' AND substr(day, 1, 4) = ?", (y,)).fetchone()
        rows = db.execute("SELECT p.px FROM ol_match m JOIN ol_px p ON p.key = m.key WHERE level = 'ITF' AND substr(day, 1, 4) = ?", (y,))
        k = Counter()
        for px, in rows:
            px = json.loads(zlib.decompress(px))
            k["seen"] += 1
            k["win"] += bool(winner(px))
            k["games"] += any(12 <= x <= 66 for x in lines(px))
            k["sets"] += any(x < 6 for x in lines(px))
        left += fl - k["seen"]
        out.append(f"{y}: {n:,} ITF matches, {fl:,} flagged as having old prices\n  looked up {k['seen']:,} · Pinnacle winner price {k['win']:,} ({t._pc(k['win'], k['seen'])}) · over/under games {k['games']:,} ({t._pc(k['games'], k['seen'])})"
                   f" · over/under sets {k['sets']:,} ({t._pc(k['sets'], k['seen'])})")
    out.append(f"still to look up: {max(left, 0):,} (one call each)")
    main: Counter = Counter()
    for px, in db.execute("SELECT p.px FROM ol_match m JOIN ol_px p ON p.key = m.key WHERE level = 'main tour'"):
        main.update(lines(json.loads(zlib.decompress(px))))
    if main:
        out.append("over/under lines on the main tour in 2024-25: " + ", ".join(f"{k:g} x{v}" for k, v in main.most_common(8)))
    days = db.execute("SELECT COUNT(*) FROM ol_day").fetchone()[0]
    if days < 2 * ((END - START).days + 1):
        out.append(f"(only {days:,} of {2 * ((END - START).days + 1):,} day lists are in, so the match totals will grow)")
    other = dict(db.execute("SELECT level, COUNT(*) FROM ol_match GROUP BY level"))
    out.append("also listed: " + ", ".join(f"{k} {v:,}" for k, v in sorted(other.items()) if k != "ITF"))
    for lv in ("ITF", "Challenger", "not sure"):
        ev = [e for e, in db.execute("SELECT event FROM ol_match WHERE level = ? GROUP BY event ORDER BY MIN(ord) LIMIT 4", (lv,))]
        if ev:
            out.append(f"  {lv}, for example: " + "; ".join(ev))
    return "\n".join(out + ["", which_way(db, base)])


def work(db, c) -> None:
    def results(tour, day):
        ms = t.results(c, tour, day)
        for m in ms:
            if lv := kind(m):
                put(db, m, day, tour, lv)
        db.execute("INSERT OR REPLACE INTO ol_day VALUES (?,?,?)", (tour, day.isoformat(), len(ms)))
        db.commit()
    done = set(db.execute("SELECT tour, day FROM ol_day"))
    # a few busy main-tour days first, for the check on whose price is whose
    first = [d for y in (2024, 2025) for d in t.wednesdays(y)]
    days = first + [START + timedelta(days=i) for i in range((END - START).days + 1)]

    def listing(ds):
        for i, d in enumerate(ds):
            for tour in ("atp", "wta"):
                if (tour, d.isoformat()) not in done:
                    results(tour, d)
                    done.add((tour, d.isoformat()))
            if d.day == 1 and len(ds) > 10:
                print(f"  listing {d:%B %Y}", flush=True)

    def prices(level, n):
        have = db.execute("SELECT COUNT(*) FROM ol_match m JOIN ol_px p ON p.key = m.key WHERE level = ?", (level,)).fetchone()[0]
        todo = db.execute("SELECT key, day FROM ol_match WHERE level = ? AND flagged = 1 AND key NOT IN (SELECT key FROM ol_px) ORDER BY ord LIMIT ?", (level, n - have if n else -1)).fetchall() if not n or have < n else []
        for i, (k, d) in enumerate(todo, 1):
            look(db, c, k, int(d[:4]))
            if i % 50 == 0:
                db.commit()
            if i % 500 == 0:
                print(f"  {level}: {i:,} of {len(todo):,} looked up", flush=True)
        db.commit()
    listing(first)
    prices("main tour", CHECK)
    listing(days)
    prices("ITF", 0)


def run(base, limit: int = CALLS, key: str = "", c=None) -> str:
    base = Path(base)
    key = key or next((os.getenv(k, "").strip() for k in t.KEYS if os.getenv(k, "").strip()), "")
    if not key and c is None:
        return "No SportsAPI365 key saved yet.\nFINISHED"
    lock = open(base / "tennisold.sqlite-lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return "It's already running. Leave it to it.\nFINISHED"
    db, c = connect(base / "tennisold.sqlite"), c or Paced(key, limit)
    end = "ALL DONE, every ITF match is looked up"
    try:
        work(db, c)
    except Full:
        end = f"Stopped at the {c.limit:,} calls we allowed. Run it again to carry on."
    except RuntimeError as e:
        end = f"STOPPED: {e}. Nothing lost, run it again to carry on."
    db.commit()
    out = count(db, base)
    db.close()
    return f"{out}\n\n{end}\ncalls used this time: {c.used:,}\nFINISHED"
