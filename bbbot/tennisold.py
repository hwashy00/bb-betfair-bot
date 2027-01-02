"""Does SportsAPI365 (Matchstat's own shop) have Pinnacle's OLD tennis prices, and are they CLOSING prices? A look only, nothing saved.

Harry, 2 Jan 2027: 'I need all Pinnacle closing lines ... I need to go further back than January'. He has a 7-day trial (10,000 calls, 4 a second;
it turns into $29 a month unless cancelled). Their manual says the archive has Pinnacle and Marathonbet from 2010, and that the first and last prices
are 'not necessarily' the opening and closing ones. We can find out: we already hold Pinnacle's real closing price on the winner for the main tour
since 2013 (`todds`) and Betfair's last price before the off on Challengers since 2016 (`tbf`).

  1. HOW MUCH: two Wednesdays a year, 2010 to now, every singles match: how many have archived prices, and in a sample how many have Pinnacle's winner
     price and Pinnacle's over/unders on total games.
  2. IS THE LAST PRICE THE CLOSING ONE: same = both players within 2% of the closing price we hold. MARK: 70% or more of at least 30 matches.
     Challengers have no Pinnacle to check against, so it's the gap to Betfair in chance of winning. MARK: half of them within 3 points.
2026 is counted but not compared, and no price is ever printed.   python -m bbbot tennisop --old   (~450 calls, ~6 minutes)"""
from __future__ import annotations

import os
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import median

import requests

from .tennis import sk_keys, td_key

BASE = "https://api.sportsapi365.com/v1/tennis"
KEYS = ("SPORTSAPI365_KEY", "TENNISDB_KEY")      # Harry saved it under the second name, thinking it was for the other site
LEVELS = {2: "Main tour", 3: "Main tour", 4: "Main tour", 7: "Main tour", 1: "Challenger+", 0: "Small ITF"}
SAMPLE = {"Main tour": 12, "Challenger+": 8, "Small ITF": 3}      # matches looked at, per level and year
FIRST, HELD = 2010, "2026-01-01"
PERIODS = ((2010, 2012), (2013, 2015), (2016, 2018), (2019, 2021), (2022, 2023), (2024, 2025), (2026, 2099))


class Client:
    def __init__(self, key: str, gap: float = 0.3, sleep=time.sleep):
        self.key, self.gap, self.sleep, self.used = key, gap, sleep, 0

    def get(self, path: str, **q) -> dict:
        err = "no answer"
        for go in range(4):
            self.sleep(self.gap if not go else 5 * go)
            self.used += 1
            try:
                r = requests.get(BASE + path, params=q, headers={"X-Gravitee-Api-Key": self.key}, timeout=40)
            except requests.RequestException as e:
                err = type(e).__name__
                continue
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                continue
            if not r.ok:
                raise RuntimeError(f"HTTP {r.status_code} on {path.split('/')[-2]}: {r.text[:150]}")
            return r.json()
        raise RuntimeError(f"{err} on {path.split('/')[-2]}")


def wednesdays(y: int) -> list[date]:
    """Busy midweek days clear of the Slams: mid-July and early October."""
    return [d + timedelta(days=(2 - d.weekday()) % 7) for d in (date(y, 7, 17), date(y, 10, 1))]


def spread(rows: list, n: int) -> list:
    return list(rows) if len(rows) <= n else [rows[i * len(rows) // n] for i in range(n)]


def level(m: dict) -> str | None:
    try:
        return LEVELS.get(int((m.get("tournament") or {}).get("rankId")))
    except (TypeError, ValueError):
        return None


def names(m: dict) -> tuple[str, str]:
    return tuple(str((m.get(p) or {}).get("name") or "") for p in ("player1", "player2"))      # the winner is first


def results(c: Client, tour: str, day: date) -> list[dict]:
    out = []
    for page in range(1, 6):
        a = c.get(f"/{tour}/results/{day.isoformat()}", filter="PlayerGroup:singles", pageSize=500, pageNo=page)
        out += a.get("data") or []
        if not a.get("hasNextPage"):
            break
    return [m for m in out if all(names(m)) and not any("/" in n for n in names(m))]


def quotes(ans: dict, *words: str) -> list[dict]:
    """Pinnacle's prices in the market whose name has one of these words in it, oldest first."""
    out = []
    for market, books in (ans.get("result") or {}).items() if isinstance(ans.get("result"), dict) else ():
        if any(w in str(market).lower() for w in words) and isinstance(books, dict):
            for b, qs in books.items():
                if "pinnacle" in str(b).lower():
                    out += [q for q in qs or [] if _f(q.get("od1")) and _f(q.get("od2"))]
    return sorted(out, key=lambda q: int(q.get("addTime") or 0))


def _f(x):
    try:
        v = float(x)
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def games(ans: dict) -> list[dict]:
    """Over/unders on the match's total games (a line of 2.5 would be sets)."""
    return [q for q in quotes(ans, "over", "total") if 12 <= (_f(q.get("line")) or 0) <= 66]


def known(base: Path) -> tuple[dict, dict]:
    """(winner key, loser key) -> [(day, price on winner, price on loser)]: Pinnacle's close on the main tour, Betfair's last price on everything."""
    pin, bf = defaultdict(list), defaultdict(list)
    path = base / "tennis.sqlite"
    if not path.exists():
        return pin, bf
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=60)
    for md, w, lo, a, b in db.execute("SELECT mdate, winner, loser, psw, psl FROM todds WHERE psw > 1 AND psl > 1 AND mdate < ?", (HELD,)):
        pin[(td_key(w), td_key(lo))].append((md, a, b))
    days = [d.isoformat() for y in range(2016, 2026) for w in wednesdays(y) for d in (w - timedelta(days=1), w, w + timedelta(days=1))]
    for md, p1, p2, a, b in db.execute(f"SELECT day, p1, p2, pre1, pre2 FROM tbf WHERE pre1 > 1 AND pre2 > 1 AND day IN ({','.join('?' * len(days))})", days):
        for k1 in sk_keys(p1):
            for k2 in sk_keys(p2):
                bf[(k1, k2)].append((md, a, b))
                bf[(k2, k1)].append((md, b, a))
    db.close()
    return pin, bf


def find(held: dict, m: dict, day: date):
    """The (winner, loser) price we hold for this match, or None."""
    w, lo = names(m)
    c = [(abs((date.fromisoformat(r[0]) - day).days), r) for a in sk_keys(w) for b in sk_keys(lo) for r in held.get((a, b), [])]
    c = [x for x in c if x[0] <= 2]
    return min(c)[1][1:] if c else None


def same(q: dict, pr) -> bool:
    return abs(_f(q["od1"]) / pr[0] - 1) <= 0.02 and abs(_f(q["od2"]) / pr[1] - 1) <= 0.02


def chance(a: float, b: float) -> float:
    return (1 / a) / (1 / a + 1 / b)


def turn(q: dict) -> dict:
    return dict(q, od1=q["od2"], od2=q["od1"])


def _pc(a, b) -> str:
    return f"{a / b:.0%}" if b else "-"


def report(c: Client, base: Path, today: date) -> str:
    pin, bf = known(base)
    n: dict = defaultdict(Counter)                 # (level, period) -> counts
    moves, late, markets = defaultdict(list), [], Counter()
    last_same = first_same = turned = cmp_ = wild = 0
    gaps: list[float] = []
    trouble: Counter = Counter()
    sample_keys = ""
    for y in range(FIRST, today.year + 1):
        print(f"... {y}", flush=True)
        rows = defaultdict(list)
        per = next(p for p in PERIODS if p[0] <= y <= p[1])
        for day in wednesdays(y):
            if day >= today:
                continue
            for tour in ("atp", "wta"):
                for m in results(c, tour, day):
                    lv = level(m)
                    if lv:
                        n[lv, per]["all"] += 1
                        if m.get("oddsAvailable"):
                            n[lv, per]["odds"] += 1
                            rows[lv].append((day, m))
                        sample_keys = sample_keys or ", ".join(sorted(m))
        for lv, ms in rows.items():
            for day, m in spread(ms, SAMPLE[lv]):
                try:
                    a = c.get("/extend/api/historical-odds/history", match_key=m.get("matchKey"), year=day.year)
                except RuntimeError as e:
                    trouble[str(e)[:120]] += 1
                    if sum(trouble.values()) >= 10 and not any(k["seen"] for k in n.values()):
                        raise RuntimeError("every price lookup is refused: " + str(e)) from None
                    continue
                k = n[lv, per]
                k["seen"] += 1
                if isinstance(a.get("result"), dict):
                    markets.update(f"{mk} [{b}]" for mk, bs in a["result"].items() if isinstance(bs, dict) for b in bs)
                win, ou = quotes(a, "result", "winner", "money"), games(a)
                k["win"] += bool(win)
                k["ou"] += bool(ou)
                if not win:
                    continue
                moves[lv, per].append(len(win))
                if day.isoformat() >= HELD:
                    continue
                if lv == "Main tour" and (pr := find(pin, m, day)):
                    cmp_ += 1
                    flip = abs(chance(_f(win[-1]["od1"]), _f(win[-1]["od2"])) - chance(*pr)) > abs(chance(_f(win[-1]["od2"]), _f(win[-1]["od1"])) - chance(*pr))
                    a0, a1 = (turn(win[0]), turn(win[-1])) if flip else (win[0], win[-1])
                    turned += flip
                    last_same += same(a1, pr)
                    first_same += same(a0, pr)
                    wild += abs(chance(_f(a1["od1"]), _f(a1["od2"])) - chance(*pr)) > 0.10
                elif lv != "Main tour" and (pr := find(bf, m, day)):
                    p, q = chance(_f(win[-1]["od1"]), _f(win[-1]["od2"])), chance(*pr)
                    gaps.append(min(abs(p - q), abs(1 - p - q)))
    out = ["OLD PINNACLE TENNIS PRICES on SportsAPI365 (a look, nothing saved)",
           "two Wednesdays a year, singles. 'flagged' = they say there are old prices; then the matches I opened\n"]
    tot: dict = defaultdict(Counter)
    for lv in SAMPLE:
        out.append(f"{lv}\nyears    matches flagged | opened winner o/u prices")
        for p in PERIODS:
            k = n.get((lv, p))
            if k:
                tot[lv].update(k)
                mv = moves.get((lv, p))
                out.append(f"{p[0]}-{min(p[1], today.year) % 100:02d} {k['all']:>8} {_pc(k['odds'], k['all']):>7} | {k['seen']:>6} {_pc(k['win'], k['seen']):>6} {_pc(k['ou'], k['seen']):>4} {f'{median(mv):.0f}' if mv else '-':>6}")
        out.append("")
    out.append("winner = Pinnacle's price on the winner; o/u = Pinnacle's over/unders on total games;\nprices = how many different ones on the winner, typically (1 = a single snapshot)")
    out.append("\nIS THE LAST PRICE THE CLOSING ONE?")
    if cmp_:
        out.append(f"main tour, against the Pinnacle closing price we hold: {cmp_} matches\n  their last price is the same: {_pc(last_same, cmp_)}\n  their first price is the same: {_pc(first_same, cmp_)}"
                   f"\n  last price miles off (10+ points, so maybe in play): {_pc(wild, cmp_)}\n  players the other way round: {turned}")
    out.append("  " + ("TOO FEW TO SAY" if cmp_ < 30 else "YES, IT'S THE CLOSING PRICE" if last_same / cmp_ >= 0.7 else "NOT SHOWN, don't use it as the closing price"))
    if gaps:
        out.append(f"Challengers and ITFs, against Betfair's last price: {len(gaps)} matches\n  typical gap {median(gaps) * 100:.1f} points, within 5 points {_pc(sum(g <= .05 for g in gaps), len(gaps))}"
                   + ("\n  TOO FEW TO SAY" if len(gaps) < 30 else "\n  FITS" if median(gaps) <= .03 else "\n  DOESN'T FIT"))
    out.append("\nmarkets seen: " + (", ".join(f"{k} {v}" for k, v in markets.most_common(14)) or "none"))
    if not sum(k["all"] for k in tot.values()):
        out.append("no matches came back in a shape I can read")
    elif not markets:
        out.append("fields on a match: " + sample_keys[:400])
    if trouble:
        out.append("refused: " + "; ".join(f"{k} x{v}" for k, v in trouble.most_common(3)))
    return "\n".join(out)


def run(base, key: str = "", c=None, today: date | None = None) -> str:
    key = key or next((os.getenv(k, "").strip() for k in KEYS if os.getenv(k, "").strip()), "")
    if not key and c is None:
        return "No SportsAPI365 key saved yet.\nFINISHED"
    c = c or Client(key)
    try:
        out = report(c, Path(base), today or date.today())
    except RuntimeError as e:
        out = f"STOPPED: {e}"
    return f"{out}\n\ncalls used: {c.used} of the trial's 10,000\nFINISHED"
