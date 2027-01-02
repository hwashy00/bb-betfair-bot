"""Is Tennis Data API (tennisdatabaseapi.com) worth paying for? Uses the FREE key, buys nothing, saves nothing.

  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/tennisdb_check.py --key    (type the key in, hidden, once)
  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/tennisdb_check.py          (the check, about 9 minutes)

Three questions, because their site answers none of them:
  1. Is Pinnacle one of the bookies, with a first price, a closing price and over/unders on total games?
  2. Is Pinnacle there in OLD years too? One July day in six different years, 3 matches each of main tour and Challenger.
     Needs a paid plan or a trial of one (Harry has 7 days, 2 Jan 2027); on the plain free key it's refused and says so.
  3. How many matches have prices, and over/unders, in each year? (all matches, then Challengers)

Plain free key: 50 calls a day, 10 a minute. This uses about 78 with old years open, 31 without.
"""
from __future__ import annotations

import getpass
import os
import sys
import time
from collections import Counter
from datetime import date, timedelta

import requests

ENV = "/opt/bbbot/.env"
NAME = "TENNISDB_KEY"
BASE = "https://api.tennisdatabaseapi.com/v1"
GAP = 6.5            # seconds between calls (they allow 10 a minute)
PER_TIER = 6         # matches looked at per level
TIERS = [("slam", "Grand Slam"), ("tour", "Main tour"), ("challenger", "Challenger"), ("itf", "ITF")]
OLD_YEARS = (2010, 2013, 2016, 2019, 2022, 2025)
PER_OLD = 3


class Stop(Exception):
    """Something that makes going on pointless (bad key, out of calls)."""


def save_key(path: str, key: str) -> None:
    """Put the key in the settings file, replacing an old one. Never prints it."""
    with open(path) as f:
        lines = [x for x in f.read().splitlines() if not x.startswith(NAME + "=")]
    with open(path, "w") as f:
        f.write("\n".join(lines + [f"{NAME}={key}"]) + "\n")


def read_key(path: str) -> str:
    try:
        with open(path) as f:
            for x in f:
                if x.startswith(NAME + "="):
                    return x.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return os.getenv(NAME, "").strip()


class Api:
    def __init__(self, key: str, gap: float = GAP):
        self.key, self.gap, self.used, self.code = key, gap, 0, ""

    def get(self, path: str, **params):
        """The answer as a dict, or None if they haven't got it. Stop if the key is refused or used up."""
        for go in range(3):
            if self.used:
                time.sleep(self.gap)
            self.used += 1
            try:
                r = requests.get(BASE + path, params=params, timeout=30,
                                 headers={"Authorization": f"Bearer {self.key}"})
            except requests.RequestException as e:
                print(f"   (no answer: {type(e).__name__}, trying again)", flush=True)
                continue
            if r.ok:
                try:
                    return r.json()
                except ValueError:
                    raise Stop("their answer wasn't readable")
            err = {}
            try:
                err = r.json().get("error") or {}
            except (ValueError, AttributeError):
                pass
            code = err.get("code", "") if isinstance(err, dict) else ""
            if r.status_code == 429 and code != "quota_exceeded" and go < 2:
                print("   (too fast for them, waiting a minute)", flush=True)
                time.sleep(self.gap * 10)
                continue
            if r.status_code in (401, 429) or code == "quota_exceeded":
                raise Stop(f"refused: {r.status_code} {code}")
            self.code = code or str(r.status_code)
            print(f"   (refused {path.split('/')[1]}: {r.status_code} {code})", flush=True)
            return None
        return None


def pick(rows: list, n: int) -> list:
    """n matches spread evenly through the list, not just the first few."""
    if len(rows) <= n:
        return list(rows)
    return [rows[i * len(rows) // n] for i in range(n)]


def is_pin(name) -> bool:
    return "pinnacle" in str(name).lower()


def look(odds: dict) -> dict:
    """What one match has, bookie by bookie: {name: {'win', 'open', 'games'}}."""
    out: dict = {}
    for name, b in (odds.get("bookmakers") or {}).items():
        b = b or {}
        o = b.get("opened") or {}
        out[name] = {"win": bool(b.get("winner") and b.get("loser")),
                     "open": bool(o.get("winner") and o.get("loser")), "games": 0}
    for t in (odds.get("markets") or {}).get("total_games") or []:
        if t.get("over") and t.get("under"):
            out.setdefault(t.get("bookmaker"), {"win": False, "open": False, "games": 0})["games"] += 1
    return out


def count(api: Api, rows: list, n: int, books: Counter) -> Counter:
    """Look at n of these matches: how many have Pinnacle's winner, first price and over/unders."""
    c: Counter = Counter()
    for m in pick(rows, n):
        ans = api.get(f"/matches/{m.get('id')}/odds")
        if ans is None:
            continue
        c["n"] += 1
        got = look((ans.get("data") or {}).get("odds") or {})
        books.update(k for k, v in got.items() if v["win"] or v["games"])
        pin = [v for k, v in got.items() if is_pin(k)]
        c["pin"] += any(v["win"] for v in pin)
        c["open"] += any(v["open"] for v in pin)
        c["games"] += any(v["games"] for v in pin)
    return c


def july_wednesday(y: int) -> date:
    """A busy midweek day for both the main tour and Challengers, clear of Wimbledon."""
    d = date(y, 7, 17)
    return d + timedelta(days=(2 - d.weekday()) % 7)


def old_years(api: Api, total: Counter, books: Counter) -> list:
    out = ["\n2. PINNACLE IN OLD YEARS (one July day each)\nyear  level        looked at  Pinnacle  first price  over/unders"]
    for y in OLD_YEARS:
        for tier, label in TIERS[1:3]:
            print(f"... {y} {label}", flush=True)
            try:
                ans = api.get("/matches", date=july_wednesday(y).isoformat(), tier=tier)
                if ans is None:
                    return out + [f"{y}  not open on this key ({api.code or 'no answer'})"]
                rows = ans.get("data") or []
                c = count(api, rows, PER_OLD, books)
            except Stop as e:
                return out + [f"stopped here, {e}"]
            total.update(c)
            out.append(f"{y}  {label:<12} {c['n']:>9} {c['pin']:>9} {c['open']:>12} {c['games']:>12}"
                       + ("   (no matches that day)" if not rows else ""))
    return out


def coverage(ans, title: str) -> list:
    """Year by year: matches, with prices, with the extra markets (men and women together)."""
    seasons = ((ans or {}).get("data") or {}).get("seasons") or {}
    if isinstance(seasons, list):       # in case it comes as a list of rows
        seasons = {f"{s.get('season')}": s for s in seasons}
    out = [f"\n{title}", "year   matches   prices   over/unders etc"]
    shown = 0
    for y in sorted(seasons, key=str):
        s = seasons[y] or {}
        parts = [v for v in s.values() if isinstance(v, dict)] or [s]
        m, o, k = (sum(int(p.get(f) or 0) for p in parts) for f in ("matches", "with_odds", "with_markets"))
        if o or k:
            shown += 1
            out.append(f"{y}  {m:>8,} {o:>8,} {k:>8,}")
    if not shown:
        out.append("nothing came back")
    return out


def run(api: Api) -> list:
    out = ["TENNIS DATA API CHECK (free key, nothing saved)"]
    books: Counter = Counter()
    pin_all = Counter()
    out.append("\n1. PINNACLE, on yesterday's matches\nlevel        looked at  Pinnacle  first price  over/unders")
    for tier, label in TIERS:
        print(f"... {label}", flush=True)
        rows = (api.get("/results/yesterday", tier=tier) or {}).get("data") or []
        c = count(api, rows, PER_TIER, books)
        pin_all.update(c)
        out.append(f"{label:<12} {c['n']:>9} {c['pin']:>9} {c['open']:>12} {c['games']:>12}"
                   + ("   (no matches yesterday)" if not rows else ""))
    out.append("\nbookies seen (matches): " + (", ".join(f"{k} {v}" for k, v in books.most_common(40)) or "none"))
    print("... year by year", flush=True)
    cov = [api.get("/meta/coverage"), api.get("/meta/coverage", tier="challenger")]     # before the old years, in case the calls run out
    old: Counter = Counter()
    old_books: Counter = Counter()
    out += old_years(api, old, old_books)
    out.append("bookies seen in old years (matches): " + (", ".join(f"{k} {v}" for k, v in old_books.most_common(40)) or "none"))
    out.append("\n3. HOW FAR BACK (any bookie, not just Pinnacle)")
    out += coverage(cov[0], "Every level")
    out += coverage(cov[1], "Challengers")
    if not pin_all["n"]:
        say = "COULDN'T TELL: no prices came back, so this says nothing either way."
    elif not pin_all["pin"] and not pin_all["games"]:
        say = f"NO PINNACLE on any of {pin_all['n']} matches yesterday."
    elif not pin_all["games"]:
        say = f"PINNACLE IS THERE ({pin_all['pin']} of {pin_all['n']}) BUT NO OVER/UNDERS."
    else:
        say = (f"PINNACLE IS THERE: winner on {pin_all['pin']} of {pin_all['n']}, over/unders on {pin_all['games']}.")
    out.append("\nYesterday: " + say)
    if not old["n"]:
        out.append("Old years: COULDN'T TELL, none came back.")
    else:
        out.append(f"Old years: Pinnacle's winner price on {old['pin']} of {old['n']} matches, over/unders on {old['games']}.")
    out.append(f"\nFINISHED. Calls used: {api.used}")
    return out


def main(argv: list) -> None:
    if "--key" in argv:
        key = getpass.getpass("Paste the Tennis Data API key and press Enter (it won't show): ").strip()
        if not key:
            raise SystemExit("Nothing pasted, nothing changed.")
        save_key(ENV, key)
        print("KEY SAVED")
        return
    key = read_key(ENV)
    if not key:
        raise SystemExit("No key yet. Run this again with --key on the end first.")
    api = Api(key)
    try:
        print("\n".join(run(api)))
    except Stop as e:
        raise SystemExit(f"STOPPED, {e}. Calls used: {api.used}")


if __name__ == "__main__":
    main(sys.argv[1:])
