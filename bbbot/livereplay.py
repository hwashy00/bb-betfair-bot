"""Harry 22 Dec: 'how would the bot have done if it got prices' - re-run TODAY'S live rules (A-K) over days the bot missed.

Prices: the Betfair Exchange price history inside the Racing API's runner odds, at 10am / 60 / 30 / 10 min before the off.
The rules are the live code itself (livetest.LiveTest, rule_i_morning). Everything it writes goes to TEMP tables, and a
TEMP view hides results from that day on, so the live tally is untouched and no rule can see the future."""
from __future__ import annotations

import json
import re
import sqlite3
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import livetest
from .factors import code
from .oddshist import _dec

UK = ZoneInfo("Europe/London")
COMM = 0.02


def exchange_at(odds: list, when: datetime) -> float | None:
    """Betfair Exchange's latest price at or before `when`."""
    best = None
    for o in odds or []:
        nm = str(o.get("bookmaker") or "").lower()
        if "betfair" not in nm or "exchange" not in nm:
            continue
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p and t <= when and (best is None or t > best[0]):
                best = (t, p)
    return best[1] if best else None


class _Quiet:
    def send(self, text: str) -> None:
        pass


def _odds(store, api, rid: str, hid: str) -> list:
    r = store.execute("SELECT raw FROM replay_odds WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
    if r:
        return json.loads(zlib.decompress(r[0]))
    try:
        odds = api._get(f"/v1/odds/{rid}/{hid}").get("odds") or []
    except RuntimeError as e:
        if "HTTP 401" in str(e) or "HTTP 403" in str(e):
            raise SystemExit(f"Racing API refused ({str(e)[:60]})")
        return []
    store.execute("INSERT OR REPLACE INTO replay_odds VALUES (?,?,?)",
                  (rid, hid, zlib.compress(json.dumps(odds, separators=(",", ":")).encode())))
    return odds


def _sandbox(path: str, day: str):
    """The history DB with the live tables swapped for empty TEMP ones and results from `day` on hidden."""
    db = sqlite3.connect(path, timeout=60)
    livetest.ensure(db)
    db.execute("CREATE TEMP TABLE livepx (day TEXT, market_id TEXT, sel INTEGER, snap TEXT, price REAL,"
               " PRIMARY KEY (market_id, sel, snap))")
    db.execute("CREATE TEMP TABLE livetest (day TEXT, rule TEXT, market_id TEXT, sel INTEGER, horse TEXT, venue TEXT,"
               " race TEXT, start TEXT, p60 REAL, p30 REAL, p10 REAL, taken REAL, score REAL, tag TEXT,"
               " PRIMARY KEY (rule, market_id, sel))")
    db.execute("CREATE TEMP TABLE k10am (day TEXT, market_id TEXT, sel INTEGER, horse TEXT, venue TEXT, start TEXT,"
               " p10am REAL, size REAL, PRIMARY KEY (day, market_id, sel))")
    db.execute(f"CREATE TEMP VIEW races2 AS SELECT * FROM main.races2 WHERE date < '{datetime.fromisoformat(day):%Y-%m-%d}'")
    return db


def replay_day(path: str, store, api, day: str, cards: list[dict]) -> dict:
    db = _sandbox(path, day)
    try:
        ran = {(r, h): (pos, bsp) for r, h, pos, bsp in db.execute(
            "SELECT ru.race_id, ru.horse_id, ru.pos, ru.bsp FROM runs ru JOIN main.races2 ra USING(race_id)"
            " WHERE ra.date >= ? AND ra.date < date(?, '+1 day')", (day, day))}
        db.commit()  # hold no read lock while the prices are fetched
        markets, px, res, books = [], {}, {}, set()
        nrun = npx = 0
        for rc in cards:
            rid = rc.get("race_id")
            if code(str(rc.get("type") or "")) not in ("H", "C") or str(rc.get("region") or "").upper() not in ("GB", "IRE"):
                continue
            try:
                off = datetime.fromisoformat(str(rc.get("off_dt")))
            except (TypeError, ValueError):
                continue
            rr = [rn for rn in rc.get("runners") or [] if (rid, rn.get("horse_id")) in ran]
            if off.date().isoformat() != day or not rr:
                continue
            loc = off.astimezone(UK)
            when = {"am": datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK),
                    **{s: off - timedelta(minutes=m) for s, m in (("p60", 60), ("p30", 30), ("p10", 10))}}
            sel = {}
            for k, rn in enumerate(rr, 1):
                sel[k] = re.sub(r"\s*\([A-Z]{2,3}\)$", "", str(rn.get("horse") or ""))
                res[(rid, k)] = ran[(rid, rn["horse_id"])]
                odds = _odds(store, api, rid, rn["horse_id"])
                books |= {str(o.get("bookmaker")) for o in odds}
                nrun += 1
                for s, t in when.items():
                    p = exchange_at(odds, t)
                    if p:
                        px[(rid, k, s)] = p
                npx += (rid, k, "p30") in px and (rid, k, "p60") in px
            store.commit()
            markets.append({"market_id": rid, "name": f"{rc.get('race_name') or ''} {rc.get('type') or ''}",
                            "venue": rc.get("course") or "", "start": off, "runners": sel})
        def prices(snap):
            return lambda ids: {m["market_id"]: {"inplay": False, "runners": {
                k: (px[(m["market_id"], k, snap)], 0.0) for k in m["runners"] if (m["market_id"], k, snap) in px}}
                for m in markets if m["market_id"] in ids}
        if npx:
            livetest.rule_i_morning(db, _Quiet(), day, markets, cards, prices("am"))
            lt = livetest.LiveTest(db, _Quiet(), day, markets, cards)
            for snap in ("p60", "p30", "p10"):
                lt._step({snap: markets}, prices(snap))
        bets = []
        for rule, mid, k, horse, venue, start, taken in db.execute(
                "SELECT rule, market_id, sel, horse, venue, start, taken FROM livetest ORDER BY rule, start"):
            pos, bsp = res[(mid, k)]
            bets.append({"rule": rule, "horse": horse, "venue": venue, "time": f"{datetime.fromisoformat(start).astimezone(UK):%H:%M}",
                         "taken": taken, "won": pos == 1, "bsp": bsp})
        live = [(r, livetest.norm(h)) for r, h in db.execute("SELECT rule, horse FROM main.livetest WHERE day=?", (day,))]
        return {"day": day, "races": len(markets), "runners": nrun, "priced": npx, "bets": bets, "live": live,
                "books": sorted(books)}
    finally:
        db.rollback()
        db.close()


def _pl(b: dict) -> float:
    return (b["taken"] - 1) * (1 - COMM) if b["won"] else -1.0


def text(days: list[dict], check: dict | None) -> str:
    out = ["REPLAY - today's live rules over the days the bot missed · Betfair Exchange prices from the Racing API's price "
           "history · Rule I at 10am, Rule B at 10 min, the rest at 30 min · NOT added to the live tally"]
    if check:
        mine = {(b["rule"], livetest.norm(b["horse"])) for b in check["bets"]}
        old = set(check["live"])
        out.append(f"\nCHECK on {check['day']} (a day the bot worked): the live bot had {len(old)} bets, the replay finds "
                   f"{len(old & mine)} of them · priced {check['priced']} of {check['runners']} runners")
        out += [f"   live only: {r} {h}" for r, h in sorted(old - mine)]
        out += [f"   replay only: {r} {h}" for r, h in sorted(mine - old)]
    allb = []
    for d in days:
        out.append(f"\n{d['day']}: {d['races']} jumps races · {d['priced']} of {d['runners']} runners priced · "
                   f"{len(d['bets'])} bets")
        if not d["priced"] and d["books"]:
            out.append("   no Betfair Exchange prices in the history - it has: " + ", ".join(d["books"][:20]))
        for b in d["bets"]:
            seen = " (already in the live tally)" if (b["rule"], livetest.norm(b["horse"])) in d["live"] else ""
            out.append(f"  {b['rule']} {b['time']} {b['venue']} {b['horse']} @ {b['taken']:.2f}"
                       f"{f' (SP {b_:.2f})' if (b_ := b['bsp']) else ''} -> {'WON' if b['won'] else 'lost'}{seen}")
        allb += d["bets"]
    out.append("\nBY RULE:")
    for r in livetest.RULE_NAMES:
        bs = [b for b in allb if b["rule"] == r]
        if bs:
            out.append(f"  {r}: {len(bs)} bets, {sum(b['won'] for b in bs)} won, {sum(map(_pl, bs)):+.1f} pts")
    if allb:
        out.append(f"  ALL: {len(allb)} bets, {sum(b['won'] for b in allb)} won, {sum(map(_pl, allb)):+.1f} pts · winners "
                   f"expected from the prices {sum(1 / b['taken'] for b in allb):.1f}")
    return "\n".join(out)


def run(path: str, store_path: str, api, days: list[str], check_day: str | None = None) -> str:
    store = sqlite3.connect(store_path)
    store.execute("CREATE TABLE IF NOT EXISTS replay_odds (race_id TEXT, horse_id TEXT, raw BLOB,"
                  " PRIMARY KEY (race_id, horse_id))")
    got = {}
    for d in days + ([check_day] if check_day else []):
        cards = [c for c in livetest.fetch_cards(api, d) if str(c.get("off_dt") or "")[:10] == d]
        if not cards:
            print(f"{d}: no racecards from the Racing API", flush=True)
        got[d] = replay_day(path, store, api, d, cards)
        print(f"{d}: {got[d]['races']} races done", flush=True)
    return text([got[d] for d in days], got.get(check_day))
