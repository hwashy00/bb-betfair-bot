"""Harry 1 Jan 2027: 'yeah do the older years.' The wind log (windlog.py) covered one year, and only 11 horses had run well in the wind and then met it again next time.
This takes jumps racing in Britain and Ireland, jumps season only, back to 2016, for two questions. Ratings against each horse's own usual, as in windlog.py. NO PRICES.

1. WHERE DOES WIND START TO MATTER? (to look at only) Races by the strongest gust round the off: under 20mph, 20 to 29, 30 to 39, 40 or more.

2. DOES WIND FORM REPEAT? JUDGED, written down before running. Take every run in 40mph+ gusts by a horse with an earlier one. Two things could tell us it will run well:
     WIND   did it run well in its last windy race?
     CALM   did it run well in its last calm race before that windy one? About as long ago, so this is what plain good form is worth
   REAL = horses that ran well in their last windy race run well this time more often than those that didn't, by more than the give or take,
          AND that gap is bigger than the calm one by more than the give or take. 100+ on each side of both.
   If the calm race tells us just as much, it was good form all along. The same at 30mph+ is to look at only.

The weather site is free but limits how much you can take, so it goes slowly, newest season first, and carries on where it left off if it's stopped. It won't fetch from 17:10 to
18:20 UTC, when the evening list is being made. The answer is only worked out once every season is in."""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np

from . import season, windlog
from .factors import code
from .weather import ARCHIVE, COURSES, course_key
from .windlog import COLUMNS, JUMPS, RUN, WIND, WINDY

FIRST, NEED, BREEZY, GAP = "2016-01-01", 100, 30.0, 45
BANDS = (("under 20mph", 0, 20), ("20 to 29mph", 20, 30), ("30 to 39mph", 30, 40), ("40mph or more", 40, 999))
PACE = 0.85                                                                     # seconds for each fortnight of weather asked for: about 4,200 an hour


class Enough(Exception):
    pass


def busy(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return (17, 10) <= (now.hour, now.minute) < (18, 20)


def wanted(db, first: str, last: str) -> list[tuple]:
    """[(course, its jumps days with no wind yet, close together)], newest first."""
    have, need = defaultdict(set), defaultdict(set)
    for c, d in db.execute("SELECT DISTINCT course, day FROM wind"):
        have[c].add(d)
    for d, c, t in db.execute("SELECT DISTINCT substr(date, 1, 10), course, type FROM races2 WHERE region IN ('GB', 'IRE') AND date >= ? AND date < ?", (first, last + "~")):
        k = course_key(c)
        if k and code(str(t or "")) in JUMPS and season.on(d) and d not in have[k]:
            need[k].add(d)
    out = []
    for k, days in need.items():
        block: list = []
        for d in sorted(days):
            if block and (date.fromisoformat(d) - date.fromisoformat(block[-1])).days > GAP:
                out.append((k, block))
                block = []
            block.append(d)
        out.append((k, block))
    return sorted(out, key=lambda b: b[1][-1], reverse=True)


def fetch(session, ask: dict, sleep=time.sleep) -> dict:
    """One request. Waits when the site says slow down; gives up for now when the day's allowance has gone."""
    waits = [65] * 3 + [900] * 5
    for w in [*waits, None]:
        try:
            r = session.get(ARCHIVE, params=ask, timeout=90)
            if r.status_code == 200 and (r.json().get("hourly") or {}).get("time"):
                return r.json()
            why = str(r.text)[:200]
        except Exception as e:  # noqa: BLE001
            why = type(e).__name__
        if "daily" in why.lower() or w is None:
            raise Enough(why)
        sleep(900 if "hourly" in why.lower() else w)
    raise Enough("no answer")


def download(db, first: str, last: str, session=None, sleep=time.sleep, now=None) -> int:
    """Returns how many blocks are still to get (0 = all in)."""
    import requests
    s = session or requests.Session()
    db.execute("PRAGMA busy_timeout = 120000")
    db.execute(WIND)
    todo = wanted(db, first, last)
    print(f"  {len(todo)} lots of weather to get, about {sum(_size(b) for _k, b in todo) * PACE / 60 + len(todo) / 60:.0f} minutes", flush=True)
    for i, (k, days) in enumerate(todo):
        if busy(now() if now else None):
            print("  stopped for the evening list", flush=True)
            return len(todo) - i
        ask = dict(latitude=COURSES[k][0], longitude=COURSES[k][1], start_date=days[0], end_date=days[-1], hourly="wind_gusts_10m,wind_speed_10m,wind_direction_10m", wind_speed_unit="mph", timezone="Europe/London")
        try:
            rows = windlog._hours(fetch(s, ask, sleep), set(days))
        except Enough as e:
            print(f"  the weather site has stopped us for now ({e})", flush=True)
            return len(todo) - i
        got = {r[0] for r in rows}
        rows += [(d, 0, None, None, None) for d in days if d not in got]           # asked for and not there: don't ask again
        db.executemany("INSERT OR REPLACE INTO wind VALUES (?,?,?,?,?,?)", [(k, *r) for r in rows])
        db.commit()
        if (i + 1) % 25 == 0:
            print(f"  {i + 1} of {len(todo)} · back to {days[0][:7]}", flush=True)
        sleep(_size(days) * PACE)
    return 0


def _size(days: list) -> float:
    return max(1.0, ((date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days + 1) / 14)


def lift(p: np.ndarray) -> float:
    """p = [(was it well before, did it run well this time)]: how much more often after a good one."""
    a, b = p[p[:, 0] == 1, 1], p[p[:, 0] == 0, 1]
    return float(a.mean() - b.mean()) if len(a) and len(b) else np.nan


def repeat(pairs: list, rng=None, goes: int = 1000) -> dict:
    """pairs = [(horse, well in last windy race, well in last calm race before that, ran well this time)]. Give or take = two standard errors, whole horses at a time."""
    rng = rng or np.random.default_rng(1)
    horse = np.unique([p[0] for p in pairs], return_inverse=True)[1]
    x = np.array([p[1:] for p in pairs], float)
    w, c = lift(x[:, [0, 2]]), lift(x[:, [1, 2]])
    n = int(horse.max()) + 1
    cell = np.zeros((n, 8))                                                     # each horse's counts, so resampling is only adding up
    for j, col in enumerate((0, 1)):
        for k, was in enumerate((1, 0)):
            m = x[:, col] == was
            cell[:, j * 4 + k * 2] = np.bincount(horse[m], x[m, 2], n)
            cell[:, j * 4 + k * 2 + 1] = np.bincount(horse[m], minlength=n)
    t = np.array([cell[rng.integers(0, n, n)].sum(0) for _ in range(goes)])
    with np.errstate(all="ignore"):
        a, b = t[:, 0] / t[:, 1] - t[:, 2] / t[:, 3], t[:, 4] / t[:, 5] - t[:, 6] / t[:, 7]
    sizes = [int((x[:, j] == v).sum()) for j in (0, 1) for v in (1, 0)]
    return dict(n=len(pairs), horses=n, wind=w, wind_g=2 * float(np.nanstd(a)), calm=c, calm_g=2 * float(np.nanstd(b)), more=w - c, more_g=2 * float(np.nanstd(a - b)), sizes=sizes,
                rates=[float(x[x[:, j] == v, 2].mean()) if (x[:, j] == v).any() else np.nan for j in (0, 1) for v in (1, 0)])


def verdict(r: dict) -> str:
    if min(r["sizes"]) < NEED:
        return f"TOO FEW TO JUDGE (smallest group {min(r['sizes'])}, {NEED} needed)"
    if r["wind"] > r["wind_g"] and r["more"] > r["more_g"]:
        return "REAL - wind form repeats, over and above good form"
    return "NOT SHOWN - " + ("a good run in the wind tells us no more than a good run on a calm day" if r["wind"] > r["wind_g"] else "a good run in the wind doesn't make another one likelier")


def collect(db, first: str, last: str) -> dict:
    """One pass through every jumps run, a year of wind at a time so it fits a small server."""
    air, by_year = {}, defaultdict(lambda: [0, 0])
    for y in range(int(first[:4]), int(last[:4]) + 1):
        for r, g in windlog.blown(db, max(first, f"{y}-01-01"), min(last, f"{y}-12-31")).items():
            if g[0] is not None:
                air[r] = g
    bands, pairs, state, windy, horses = {b[0]: Counter() for b in BANDS}, {WINDY: [], BREEZY: []}, {}, [], defaultdict(list)
    cur = None
    for x in windlog.runs(db, first, last, air):
        if not x["jumps"] or not season.on(x["day"]):
            continue
        g, h = x["gust"], x["horse_id"]
        by_year[x["day"][:4]][0] += 1
        by_year[x["day"][:4]][1] += g >= WINDY
        b = next(b[0] for b in BANDS if b[1] <= g < b[2])
        bands[b]["runs"] += 1
        bands[b]["out"] += not x["pos"]
        bands[b][x["how"]] += 1
        if g >= WINDY:
            windy.append(tuple(x[c] for c in COLUMNS))
            horses[(h, x["horse"])].append((x["day"], x["how"]))
        if x["how"] == "?":
            continue
        if h != cur:
            cur, state = h, {k: [None, None, None] for k in pairs}              # last windy run good?, the calm one before it good?, latest calm one good?
        good = x["how"] == "WELL"
        for k, s in state.items():
            if g >= k:
                if s[0] is not None and s[1] is not None:
                    pairs[k].append((h, s[0], s[1], good))
                s[0], s[1] = good, s[2]
            else:
                s[2] = good
    return dict(bands=bands, pairs=pairs, years=by_year, windy=windy, horses=horses)


def report(d: dict, first: str, last: str) -> str:
    out = [f"WIND AND JUMPERS · {first} to {last} · Britain and Ireland, jumps season · ratings against the horse's own usual, no prices", "\nHOW MUCH OF IT WAS WINDY (a jump between years would mean the weather data changed, not the weather)",
           "  " + " · ".join(f"{y} {w / max(n, 1):.0%} of {n}" for y, (n, w) in sorted(d["years"].items())), "\nWHERE DOES WIND START TO MATTER? (to look at only)"]
    for b, _lo, _hi in BANDS:
        c = d["bands"][b]
        known = c["WELL"] + c["BADLY"] + c["USUAL"]
        out.append(f"  {b}: {c['runs']} runs · ran well {c['WELL'] / max(known, 1):.1%} · ran badly {c['BADLY'] / max(known, 1):.1%} · didn't finish {c['out'] / max(c['runs'], 1):.1%}")
    out.append("\nDOES WIND FORM REPEAT?")
    say = ""
    for k, lab in ((WINDY, "40mph+ (JUDGED)"), (BREEZY, "30mph+ (to look at only)")):
        if not d["pairs"][k]:
            out.append(f"  {lab}: nobody with two windy runs")
            say = say or "TOO FEW TO JUDGE"
            continue
        r = repeat(d["pairs"][k])
        a, b, e, f = r["rates"]
        out += [f"  {lab}: {r['n']} windy runs by {r['horses']} horses with an earlier one",
                f"    ran well in its last WINDY race: {a:.0%} ran well this time ({r['sizes'][0]}) · didn't: {b:.0%} ({r['sizes'][1]}) · gap {r['wind']:+.1%} (give or take {r['wind_g']:.1%})",
                f"    ran well in the CALM race before it: {e:.0%} ({r['sizes'][2]}) · didn't: {f:.0%} ({r['sizes'][3]}) · gap {r['calm']:+.1%} (give or take {r['calm_g']:.1%})",
                f"    the wind race tells us {r['more']:+.1%} more than the calm one (give or take {r['more_g']:.1%})"]
        say = say or verdict(r)
    since = (date.fromisoformat(last) - timedelta(days=365)).isoformat()
    good = []
    for (_h, name), v in d["horses"].items():
        w, n = sum(k == "WELL" for _d, k in v), sum(k != "?" for _d, k in v)
        if n >= 3 and w / n >= 0.6 and v[-1][0] >= since:
            good.append((w, n, name, v[-1][0]))
    out.append(f"\nSTILL AROUND AND GOOD IN THE WIND: three or more windy runs, ran well in 6 out of 10 or better, last one in the past year ({len(good)} horses)")
    out += [f"  {name} · well in {w} of {n}, last {day}" for w, n, name, day in sorted(good, key=lambda g: (-g[0], g[1]))[:40]]
    return "\n".join(out + [f"\nVERDICT (written down before running): {say}"])


def run(hist, first: str = FIRST, last: str | None = None, session=None, sleep=time.sleep, now=None) -> str:
    db, last = hist.db, last or (date.today() - timedelta(days=1)).isoformat()
    left = download(db, first, last, session, sleep, now)
    if left:
        return f"NOT ALL IN YET: {left} lots still to get. Run the same command again later and it carries on from here. No answer until they're all in"
    d = collect(db, first, last)
    db.execute(RUN)
    db.executemany(f"INSERT OR IGNORE INTO windrun VALUES ({','.join('?' * len(COLUMNS))})", d["windy"])      # so --today and --horse= know the older years too
    db.commit()
    return report(d, first, last)
