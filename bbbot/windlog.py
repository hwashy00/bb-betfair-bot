"""Harry 1 Jan 2027: 'get the weather over the past year, find the days with strong winds and what courses were running that day, log it all and then build a write up. Record
every horse's result on that day and who ran well.'

Wind is hour by hour from Open-Meteo (free, the same place as our rain), mph. Each race gets the strongest gust in the hour around its off. WINDY = 40mph or more.
Every runner in Britain and Ireland in a windy race goes in the log (table `windrun`, and a spreadsheet file): where it finished, how far beaten, its rating and its usual.

  USUAL      the middle of its last six ratings before that day, jumps and Flat kept apart, three or more needed
  RAN WELL   won, or 5lb+ above its usual        RAN BADLY  10lb+ below it, or didn't finish        otherwise AS USUAL
Ratings, not prices: nothing here says what backing them would have made, so 2026 stays shut for the betting test. Gusts are from a weather model on a grid of several miles,
so a hilltop like Exeter can be windier than it says.

One year of runs only tells you who HAS done it. Whether it's a real liking is asked at the bottom: did horses that ran well in the wind do it again in the next one more often
than they did on a calm day?"""
from __future__ import annotations

import csv
import logging
import sqlite3
import time
from collections import Counter, defaultdict, deque
from datetime import date, timedelta

import numpy as np

from .factors import code
from .weather import ARCHIVE, COURSES, _get, course_key
from .yardday import _hhmm

log = logging.getLogger(__name__)
RECENT = "https://api.open-meteo.com/v1/forecast"
WINDY, WELL, BADLY, LAST, NEED = 40.0, 5.0, 10.0, 6, 3
WIND = "CREATE TABLE IF NOT EXISTS wind (course TEXT, day TEXT, hour INTEGER, gust REAL, speed REAL, dir REAL, PRIMARY KEY (course, day, hour))"
RUN = ("CREATE TABLE IF NOT EXISTS windrun (day TEXT, off TEXT, course TEXT, type TEXT, hcap INTEGER, dist REAL, going TEXT, gust REAL, speed REAL, dir TEXT, race_id TEXT, horse_id TEXT, horse TEXT,"
       " pos INTEGER, field INTEGER, lengths REAL, rpr REAL, usual REAL, diff REAL, how TEXT, PRIMARY KEY (race_id, horse_id))")
COLUMNS = ("day", "off", "course", "type", "hcap", "dist", "going", "gust", "speed", "dir", "race_id", "horse_id", "horse", "pos", "field", "lengths", "rpr", "usual", "diff", "how")
JUMPS = ("H", "C", "B")


def point(deg) -> str:
    return "" if deg is None else ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[int((deg + 22.5) // 45) % 8]


def _hours(js: dict, days: set) -> list:
    h = js.get("hourly") or {}
    return [(t[:10], int(t[11:13]), g, s, d) for t, g, s, d in zip(h.get("time") or [], h.get("wind_gusts_10m") or [], h.get("wind_speed_10m") or [], h.get("wind_direction_10m") or [])
            if t[:10] in days and 10 <= int(t[11:13]) <= 22 and g is not None]


def meetings(db, first: str, last: str) -> dict:
    """{course key: days it raced}, and the names we have no position for under None."""
    out = defaultdict(set)
    for d, c in db.execute("SELECT DISTINCT substr(date, 1, 10), course FROM races2 WHERE region IN ('GB', 'IRE') AND date >= ? AND date < ?", (first, last + "~")):
        k = course_key(c)
        out[k].add(d if k else str(c))
    return out


def download(db, first: str, last: str, session=None, wait: float = 3.0) -> tuple[int, list]:
    """Wind for every day there was racing. Carries on where it left off. Returns (course-days now on file, courses that couldn't be had)."""
    import requests
    s, missed = session or requests.Session(), []
    db.execute(WIND)
    meet = meetings(db, first, last)
    for k, days in sorted((k, v) for k, v in meet.items() if k):
        need = days - {d for d, in db.execute("SELECT DISTINCT day FROM wind WHERE course=?", (k,))}
        if not need:
            continue
        ask = dict(latitude=COURSES[k][0], longitude=COURSES[k][1], hourly="wind_gusts_10m,wind_speed_10m,wind_direction_10m", wind_speed_unit="mph", timezone="Europe/London")
        try:
            rows = _hours(_get(s, ARCHIVE, ask | dict(start_date=min(need), end_date=max(need))), need)
            late = {d for d in need - {r[0] for r in rows} if d >= (date.today() - timedelta(days=14)).isoformat()}      # the archive runs a few days behind
            if late:
                rows += _hours(_get(s, RECENT, ask | dict(past_days=16, forecast_days=1)), late)
        except Exception as e:  # noqa: BLE001 - one course shouldn't stop the rest; run again and it carries on
            log.warning("wind %s: %s", k, str(e)[:120])
            missed.append(k)
            continue
        db.executemany("INSERT OR REPLACE INTO wind VALUES (?,?,?,?,?,?)", [(k, *r) for r in rows])
        db.commit()
        print(f"  {k}: {len({r[0] for r in rows})} race days", flush=True)
        time.sleep(wait)
    return db.execute("SELECT COUNT(*) FROM (SELECT DISTINCT course, day FROM wind WHERE day BETWEEN ? AND ?)", (first, last)).fetchone()[0], missed


def blown(db, first: str, last: str) -> dict:
    """{race_id: (gust, speed, direction)}. An hour's gust is the strongest in the hour before it, so a 1.40 race takes the 1 o'clock and 2 o'clock figures."""
    air = {(c, d, h): (g, s, w) for c, d, h, g, s, w in db.execute("SELECT course, day, hour, gust, speed, dir FROM wind WHERE gust IS NOT NULL AND day BETWEEN ? AND ?", (first, last))}
    out = {}
    for r, d, c, off in db.execute("SELECT race_id, substr(date, 1, 10), course, off FROM races2 WHERE region IN ('GB', 'IRE') AND date >= ? AND date < ?", (first, last + "~")):
        t = _hhmm(off)
        got = [air[x] for x in ((course_key(c), d, int(t[:2]) + i) for i in (0, 1)) if x in air] if t[:2].isdigit() else []
        if got:
            out[r] = max(got, key=lambda g: g[0])
    return out


def judge(pos, nf, rpr, usual) -> str:
    if pos == 1:
        return "WELL"
    if nf or pos is None:
        return "BADLY"
    if not rpr or usual is None:
        return "?"
    return "WELL" if rpr - usual >= WELL else "BADLY" if rpr - usual <= -BADLY else "USUAL"


def runs(db, first: str, last: str, air: dict):
    """Every run in the period that has wind, horse by horse in date order, with its usual rating from before that day."""
    back, cur, past = f"{int(first[:4]) - 2}{first[4:]}", None, {}
    for h, name, d, off, c, typ, hc, dist, going, field, r, pos, nf, ovr, rpr in db.execute(
            "SELECT ru.horse_id, ru.horse, substr(ra.date, 1, 10), ra.off, ra.course, ra.type, ra.hcap, ra.dist, ra.going, ra.field, ra.race_id, ru.pos, ru.nf, ru.ovr, ru.rpr FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= ? AND ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ru.horse_id, ra.date, ra.off", (back, last + "~")):
        if h != cur:
            cur, past = h, {True: deque(maxlen=LAST), False: deque(maxlen=LAST)}
        jumps = code(str(typ or "")) in JUMPS
        old = past[jumps]
        if d >= first and r in air:
            usual = float(np.median(old)) if len(old) >= NEED else None
            g, s, w = air[r]
            yield dict(day=d, off=_hhmm(off), course=c, type=typ, hcap=hc, dist=dist, going=going, gust=g, speed=s, dir=point(w), race_id=r, horse_id=h, horse=name, pos=pos, field=field, lengths=ovr, rpr=rpr,
                       usual=usual, diff=rpr - usual if rpr and usual is not None else None, how=judge(pos, nf, rpr, usual), jumps=jumps)
        if rpr and rpr > 0:
            old.append(rpr)


def place(x: dict) -> str:
    return f"{x['pos']} of {x['field']}" if x["pos"] else "didn't finish"


def line(x: dict) -> str:
    return (f"{x['day'][8:]}/{x['day'][5:7]}/{x['day'][2:4]} {x['course']} {x['off']} · {x['gust']:.0f}mph {x['dir']} · {place(x)}" + (f", beaten {x['lengths']:g}L" if x["pos"] and x["pos"] > 1 and x["lengths"] else "")
            + (f" · rated {x['rpr']:.0f}, usual {x['usual']:.0f} ({x['diff']:+.0f})" if x["diff"] is not None else ""))


def report(windy: list, nexts: dict, ran: dict, first: str, last: str, races: int, without: int) -> str:
    """windy = every run in a windy race, nexts = {(ran well in the wind, next one windy): [times it ran well, out of]}, ran = {windy: Counter of how}."""
    meet = defaultdict(list)
    for x in windy:
        meet[(x["day"], x["course"])].append(x)
    jm = {k: v for k, v in meet.items() if any(x["jumps"] for x in v)}
    out = [f"HORSES IN HIGH WINDS · {first} to {last} · Britain and Ireland · windy = gusts of {WINDY:.0f}mph+ around the off",
           f"  {len(windy)} runs in {len({x['race_id'] for x in windy})} windy races at {len(meet)} meetings, out of {races} races with wind on file" + (f" ({without} races without)" if without else ""),
           f"  {sum(x['jumps'] for x in windy)} of them over jumps, at {len(jm)} meetings. The Flat is in the log but not below",
           "\nEVERY WINDY JUMPS MEETING, strongest first: day, course, top gust and direction, windy races, runners, how many ran well / badly"]
    for (d, c), v in sorted(jm.items(), key=lambda m: -max(x["gust"] for x in m[1])):
        t = max(v, key=lambda x: x["gust"])
        out.append(f"  {d} {c} · {t['gust']:.0f}mph {t['dir']} · {len({x['race_id'] for x in v})} races, {len(v)} runners · {sum(x['how'] == 'WELL' for x in v)} / {sum(x['how'] == 'BADLY' for x in v)}")
    by = defaultdict(list)
    for x in windy:
        if x["jumps"]:
            by[(x["horse_id"], x["horse"])].append(x)
    twice = sorted(((k, v) for k, v in by.items() if sum(x["how"] == "WELL" for x in v) >= 2), key=lambda kv: (-sum(x["how"] == "WELL" for x in kv[1]), len(kv[1]), kv[0][1] or ""))
    out.append(f"\nRAN WELL IN THE WIND TWICE OR MORE over jumps ({len(twice)} horses): every windy run it had")
    for (_h, name), v in twice[:40]:
        out += [f"  {name} · well in {sum(x['how'] == 'WELL' for x in v)} of {len(v)}"] + [f"     {line(x)}" for x in v]
    best = sorted((x for x in windy if x["jumps"] and x["how"] == "WELL" and x["diff"] is not None), key=lambda x: -x["diff"])
    out += ["\nTHE 25 BIGGEST STEPS UP over jumps, against their usual"] + [f"  {x['horse']} · {line(x)}" for x in best[:25]]
    bad = sorted(((k, v) for k, v in by.items() if len(v) >= 2 and all(x["how"] == "BADLY" for x in v)), key=lambda kv: (-len(kv[1]), kv[0][1] or ""))
    out += [f"\nRAN BADLY EVERY TIME IT WAS WINDY, two runs or more over jumps ({len(bad)} horses)"] + [f"  {name} · {len(v)} runs: " + ", ".join(f"{x['day'][8:]}/{x['day'][5:7]} {x['course']} {place(x)}" for x in v) for (_h, name), v in bad[:25]]
    share = lambda c: c["WELL"] / max(sum(n for k, n in c.items() if k != "?"), 1)  # noqa: E731
    out += ["\nIS IT A REAL LIKING? (jumps)", f"  ran well in any windy race {share(ran[True]):.0%}, in any calm race {share(ran[False]):.0%}"]
    for was, lab in ((True, "ran WELL in the wind"), (False, "did NOT run well in the wind")):
        w, c = nexts[(was, True)], nexts[(was, False)]
        out.append(f"  {lab}: next time ran well {w[0]} of {w[1]} if it was windy again ({w[0] / max(w[1], 1):.0%}), {c[0]} of {c[1]} if it was calm ({c[0] / max(c[1], 1):.0%})")
    (a, n), (b, m) = nexts[(True, True)], nexts[(True, False)]
    if min(n, m) < 100:
        say = f"TOO FEW TO SAY ({n} ran well in the wind and got a windy race next time, 100 needed)"
    else:
        p, q, pool = a / n, b / m, (a + b) / (n + m)
        g = 2 * (pool * (1 - pool) * (1 / n + 1 / m)) ** 0.5
        say = f"{'YES, wind form repeats better in the wind' if p - q > g else 'NOT SHOWN, they were no likelier to do it again in the wind than on a calm day'} ({p - q:+.0%}, give or take {g:.0%})"
    return "\n".join(out + ["  " + say])


def build(db, first: str, last: str, sheet: str) -> str:
    db.execute(RUN)
    air = blown(db, first, last)
    windy, ran, nexts, was = [], {True: Counter(), False: Counter()}, {(a, b): [0, 0] for a in (True, False) for b in (True, False)}, {}
    for x in runs(db, first, last, air):
        w = x["gust"] >= WINDY
        if w:
            windy.append(x)
        if x["jumps"]:
            ran[w][x["how"]] += 1
            prev = was.pop(x["horse_id"], None)
            if prev is not None and x["how"] != "?":
                nexts[(prev, w)][0] += x["how"] == "WELL"
                nexts[(prev, w)][1] += 1
            if w and x["how"] != "?":
                was[x["horse_id"]] = x["how"] == "WELL"
    db.execute("DELETE FROM windrun WHERE day BETWEEN ? AND ?", (first, last))
    db.executemany(f"INSERT OR REPLACE INTO windrun VALUES ({','.join('?' * len(COLUMNS))})", [tuple(x[c] for c in COLUMNS) for x in windy])
    db.commit()
    with open(sheet, "w", newline="") as f:
        o = csv.writer(f)
        o.writerow(["Date", "Time", "Course", "Race type", "Handicap", "Furlongs", "Going", "Gust mph", "Wind mph", "Wind from", "Horse", "Finished", "Runners", "Beaten (lengths)", "Rating", "Usual rating", "Above or below usual", "How it ran"])
        for x in sorted(windy, key=lambda x: (x["day"], x["course"] or "", x["off"], x["pos"] or 99)):
            o.writerow([x[c] if c != "hcap" else ("yes" if x[c] else "no") for c in COLUMNS if c not in ("race_id", "horse_id")])
    total = db.execute("SELECT COUNT(*) FROM races2 WHERE region IN ('GB', 'IRE') AND date >= ? AND date < ?", (first, last + "~")).fetchone()[0]
    return report(windy, nexts, ran, first, last, len(air), total - len(air))


def look(db, day: str | None, horse: str | None) -> str:
    """One day of the log, every runner, or one horse's windy runs."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='windrun'").fetchone():
        return "Nothing logged yet: run rules --windlog first."
    db.row_factory = sqlite3.Row
    got = [dict(r) for r in (db.execute("SELECT * FROM windrun WHERE horse LIKE ? ORDER BY day", (horse.strip() + "%",)) if horse else db.execute("SELECT * FROM windrun WHERE day=? ORDER BY course, off, COALESCE(pos, 99)", (day,)))]
    db.row_factory = None
    out, race = [f"{horse or day}: {len(got)} runs in gusts of {WINDY:.0f}mph+"], None
    for x in got:
        if not horse and x["race_id"] != race:
            race = x["race_id"]
            out.append(f"\n{x['off']} {x['course']} · {x['type']} {x['dist'] or 0:g}f · {x['going']} · {x['gust']:.0f}mph {x['dir']}")
        how = {"WELL": " ✅", "BADLY": " ❌"}.get(x["how"], "")
        out.append(f"  {x['horse']}{how} · " + (line(x) if horse else place(x) + (f" · {x['diff']:+.0f} on its usual" if x["diff"] is not None else "")))
    return "\n".join(out)


def today(db, races: list[dict], day: str, session=None) -> str:
    """Today's runners in Britain and Ireland that have a windy run in the log, race by race, with today's forecast gust. Jumps horses by their jumps runs, Flat by Flat."""
    import requests
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='windrun'").fetchone():
        return "Nothing logged yet: run rules --windlog first."
    s, air, old = session or requests.Session(), {}, defaultdict(list)
    db.row_factory = sqlite3.Row
    for r in db.execute("SELECT * FROM windrun WHERE day < ? ORDER BY day", (day,)):
        old[(r["horse_id"], code(str(r["type"] or "")) in JUMPS)].append(dict(r))
    db.row_factory = None
    races = [rc for rc in races if str(rc.get("region") or "").upper() in ("GB", "IRE") and "abandon" not in str(rc.get("race_status") or "").lower() and not rc.get("is_abandoned")]
    for k in sorted({course_key(rc.get("course")) for rc in races} - {None}):
        try:
            for _d, h, g, _s, w in _hours(_get(s, RECENT, dict(latitude=COURSES[k][0], longitude=COURSES[k][1], hourly="wind_gusts_10m,wind_speed_10m,wind_direction_10m", wind_speed_unit="mph",
                                                             timezone="Europe/London", start_date=day, end_date=day), tries=2), {day}):
                air[(k, h)] = (g, w)
        except Exception as e:  # noqa: BLE001 - the horses still show without it
            log.warning("wind %s: %s", k, str(e)[:120])
    out, n = [f"TODAY'S RUNNERS WITH A WINDY RUN BEHIND THEM · {day} · log: gusts of {WINDY:.0f}mph+", "  ✅ ran well  ❌ ran badly  ➖ as usual or can't tell"], 0
    for rc in sorted(races, key=lambda rc: (str(rc.get("course")), _hhmm(rc.get("off_dt") or rc.get("off_time")))):
        t, k, jumps = _hhmm(rc.get("off_dt") or rc.get("off_time")), course_key(rc.get("course")), code(str(rc.get("type") or "")) in JUMPS
        got = [(r.get("horse"), old[(r.get("horse_id"), jumps)]) for r in rc.get("runners") or [] if str(r.get("number") or "").upper() != "NR" and (r.get("horse_id"), jumps) in old]
        if not got:
            continue
        g = max((air[(k, h)] for h in (int(t[:2]), int(t[:2]) + 1) if (k, h) in air), default=None, key=lambda a: a[0])
        out.append(f"\n{t} {rc.get('course')} · " + (f"gusts {g[0]:.0f}mph {point(g[1])} forecast{' 💨' if g[0] >= WINDY else ''}" if g else "no forecast"))
        for name, v in sorted(got, key=lambda x: -sum((y["how"] == "WELL") - (y["how"] == "BADLY") for y in x[1])):
            n += 1
            out += [f"  {name}"] + [f"    {dict(WELL='✅', BADLY='❌').get(x['how'], '➖')} {line(x)}" for x in v]
    return "\n".join(out + [f"\n{n} runners today have a run in {WINDY:.0f}mph+ gusts on file"])


def run(hist, base, first: str | None = None, last: str | None = None, day: str | None = None, horse: str | None = None, send=None, session=None, wait: float = 3.0) -> str:
    db = hist.db
    if day or horse:
        return look(db, day, horse)
    last = last or (date.today() - timedelta(days=1)).isoformat()
    first = first or (date.fromisoformat(last) - timedelta(days=364)).isoformat()
    n, missed = download(db, first, last, session, wait)
    lost = sorted(meetings(db, first, last).get(None, ()))
    print(f"  wind on file for {n} race days" + (f" · couldn't get {', '.join(missed)}, run it again" if missed else "") + (f" · no position for {', '.join(lost)}" if lost else ""), flush=True)
    sheet = str(base / "windlog.csv")
    txt = build(db, first, last, sheet)
    if send:
        txt += ("\n\nThe spreadsheet with every runner has gone to your Telegram" if send(sheet, f"Every runner in {WINDY:.0f}mph+ gusts, {first} to {last}")
                else "\n\nThe spreadsheet didn't send; it's saved as windlog.csv next to the database")
    return txt
