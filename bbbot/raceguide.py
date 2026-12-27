"""Harry 26 Dec: 'we downloaded all race times from each track, and we'd make the speeds our self. So download kempton for every class race, right down
the times then go from there. Compare with similar tracks too' - one page per race, off OUR OWN times (stored results + horse careers, 2016 on).

  1. the track: average and quickest winning time by class, scaled to today's trip, on today's ground where there's enough of it;
  2. similar tracks: what the same race usually takes there;
  3. the horses: each one's own times turned into seconds quicker or slower than the usual winner of a race like today's;
  4. pace: how each usually races, and what that makes the race.

How a time becomes comparable (rules.race_time_flags): seconds a furlong, less the track's standard for the trip, less how slow the ground was that day
(the middle of that meeting's races, allowing for their class). So Taunton on soft and Kempton on good end up on one scale.
A reading aid only: no price, no bet, nothing logged or sent."""
from __future__ import annotations

import os
import pickle
import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from . import ownlive
from .courses import _clean, detail
from .factors import code as _code
from .featuretable import GO5, going5
from .harryread import GRID, kind, pace
from .harryread import style as usual
from .missed import _num
from .rules import LB_SPF

RECENT, RUNS, NEAR = 730, 6, 0.6
LAST, SLOW, ODD = 7, 0.15, 0.4   # --last7: runs shown; s/f the winner was off the usual one for its class to call the race slow or quick; quicker than this is hard to believe
TRIP, WILD = 0.15, 0.6      # a run only counts if its trip was within 15% of today's (a 2m time stretched to 3m gave "18.4s quicker" on 26 Dec)...
# ...and it wasn't 0.6 s/f+ quicker than the usual winner: nothing is that good, so the time or the day's ground is wrong
SAYS = {"F": "led", "P": "handy", "M": "midfield", "H": "held up"}
WHAT = {"weak": "NO CONFIRMED LEADER - likely steady", "lone leader": "LONE LEADER", "strong": "2+ LEADERS - likely strong"}
KIND = {"H": "hurdles", "C": "chases", "B": "bumpers"}


def mins(t: float) -> str:
    t = round(t, 1)
    return f"{int(t // 60)}:{t % 60:04.1f}"


def ready(rows: list[dict]) -> list[dict]:
    """Races whose day's ground could be judged (3+ timed races at the meeting), with 'speed': s/f against the standard, on one scale everywhere."""
    n: dict = defaultdict(int)
    for r in rows:
        if r.get("dev") is not None:
            n[(r["course"], r["day"])] += 1
    out = []
    for r in rows:
        if r.get("dev") is not None and n[(r["course"], r["day"])] >= 3 and abs(r["dev"] - r["ga"]) < 3:      # 3 s/f out is a wrong time or trip, not a slow horse
            r["speed"] = r["dev"] - r["ga"]
            out.append(r)
    return out


def par(rows: list[dict], cod: str, cls, hcap: bool) -> tuple[float, str]:
    """The usual winner's speed in a race like this one."""
    like = [r["speed"] for r in rows if r["code"] == cod and r["cls"] == cls and r["hcap"] == hcap]
    kind = "handicaps" if hcap else "non-handicaps"
    if len(like) >= 30:
        return median(like), f"Class {cls} {kind}" if cls else kind
    like = [r["speed"] for r in rows if r["code"] == cod and r["cls"] == cls]
    if len(like) >= 30:
        return median(like), f"Class {cls} races"
    return median([r["speed"] for r in rows if r["code"] == cod] or [0.0]), "all races"


def track_times(rows: list[dict], course: str, cod: str, dist: float, g: int) -> list[str]:
    here = [r for r in rows if r["course"] == course and r["code"] == cod and abs(r["dist"] - dist) <= NEAR]
    out = [f"1. {course.upper()}: winning times over this trip ({len(here)} {KIND[cod]} since 2016)"]
    if not here:
        return out + ["  none on file"]
    for c in sorted({r["cls"] for r in here}, key=lambda c: c or 9):
        of = [r for r in here if r["cls"] == c]
        on = [r for r in of if going5(r["going"]) == g]
        use, lab = (on, GO5[g]) if g >= 0 and len(on) >= 3 else (of, "any ground")
        ts = [r["spf"] * dist for r in use]
        out.append(f"  Class {c or '?'}: average {mins(sum(ts) / len(ts))} · quickest {mins(min(ts))} ({len(ts)} on {lab})")
    return out


def similar(rows: list[dict], course: str, cod: str, dist: float, g: int, cls) -> list[str]:
    kind = detail(course, "Hurdle")
    same = [r for r in rows if r["code"] == cod and detail(r["course"], "Hurdle") == kind and abs(r["dist"] - dist) <= 1.0 and (g < 0 or going5(r["going"]) == g)]
    fast = median([r["speed"] for r in same if r["cls"] == cls] or [r["speed"] for r in same] or [0.0])
    by = defaultdict(list)
    for r in same:
        by[r["course"]].append((r["spf"] - r["speed"] + fast) * dist)      # the winner's class taken out, today's put in: the track and the ground are what's left
    av = {c: sum(v) / len(v) for c, v in by.items() if len(v) >= 5}
    out = [f"2. SIMILAR TRACKS ({kind.replace('-', ', ')}): the same race there" + (f", on {GO5[g]}" if g >= 0 else "")]
    if course not in av or len(av) < 2:
        return out + ["  not enough races to compare"]
    return out + ["  " + f"{course} {mins(av[course])}"] + [
        f"  {c} {mins(t)} ({abs(t - av[course]):.1f}s {'quicker' if t < av[course] else 'slower'})" for c, t in sorted(av.items(), key=lambda x: x[1]) if c != course]


def horse_runs(rows: list[dict], ids: set, day: str) -> dict:
    """{horse_id: [its timed runs before today, newest first]}"""
    since = (date.fromisoformat(day) - timedelta(days=RECENT)).isoformat()
    out = defaultdict(list)
    for r in rows:
        if since <= str(r["day"])[:10] < day:
            for x in r["runners"]:
                if x.get("horse_id") in ids:
                    t = _num(x.get("time"))
                    if t and t >= r["time"] - 0.5:
                        out[x["horse_id"]].append(dict(day=str(r["day"])[:10], course=r["course"], code=r["code"], dist=r["dist"], cls=r["cls"], going=r["going"], pos=x.get("position"), hcap=r["hcap"], race=r["speed"],
                                                       speed=r["speed"] + t / r["dist"] - r["spf"], lbs=_num(x.get("weight_lbs"))))
    for v in out.values():
        v.sort(key=lambda z: z["day"], reverse=True)
    return out


def secs(run: dict, usual_: float, dist: float, lbs: float | None) -> float:
    """Seconds slower (+) or quicker (-) than the usual winner of today's race, over today's trip and with today's weight."""
    w = (run["lbs"] - lbs) if run["lbs"] and lbs else 0.0
    return (run["speed"] - LB_SPF * w - usual_) * dist


def say(s: float) -> str:
    return "level with it" if abs(s) < 0.05 else f"{abs(s):.1f}s {'quicker' if s < 0 else 'slower'}"


def timed(r: dict, runs: dict, pars: dict, cod: str, dist: float) -> tuple[list, str]:
    """([(seconds against the usual winner, run), ...] newest first, what they were in if not today's sort of race)"""
    lbs, got = _num(r.get("lbs") or r.get("weight_lbs")), [x for x in runs.get(r["horse_id"], []) if abs(x["dist"] / dist - 1) <= TRIP]
    alt = "H" if cod == "C" else "B"      # first time over fences: its hurdles times; first time over hurdles: its bumpers
    mine = [x for x in got if x["code"] == cod][:RUNS]
    use = mine or [x for x in got if x["code"] == alt][:RUNS]
    return [z for z in ((secs(x, pars[x["code"]], dist, lbs), x) for x in use) if z[0] > -WILD * dist], "" if mine else KIND[alt]


def horses(rs: list[dict], runs: dict, pars: dict, course: str, cod: str, dist: float) -> list[str]:
    here, lines, blank = kind(course), [], []
    for r in rs:
        s, other = timed(r, runs, pars, cod, dist)
        if not s:
            blank.append(str(r.get("horse")))
            continue
        best = min(s, key=lambda z: z[0])
        like = [z for z in s if kind(z[1]["course"]) == here]
        where = lambda x: f"{x['course']} {date.fromisoformat(x['day']):%d %b %y}, {x['dist'] / 8:.3g}m, {str(x['going']).split(',')[0].split('(')[0].strip().lower() or '?'}"  # noqa: E731
        txt = f"  {r.get('horse')}{f' ({other} only)' if other else ''}: best {say(best[0])} ({where(best[1])})"
        if s[0][1] is not best[1]:
            txt += f"\n     last run {say(s[0][0])} ({where(s[0][1])})"
        txt += f"\n     similar tracks: {say(min(like)[0]) if (like := sorted(like, key=lambda z: z[0])) else 'no time'} · {len(s)} timed run{'s' * (len(s) > 1)}"
        lines.append((bool(other), best[0], txt))
    return [t for _b, _s, t in sorted(lines, key=lambda z: z[:2])] + ([f"  No times near this trip: {', '.join(blank)}"] if blank else [])


def styles(db, ids: list) -> dict:
    """{horse_id: [how it raced, newest first]}, all jumps runs and bumpers."""
    out = {}
    for h in ids:
        out[h] = [s for _d, s, t in sorted(db.execute("SELECT ra.date, ru.style, ra.type FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=? AND ru.style IS NOT NULL", (h,)), reverse=True)
                  if s in SAYS and _code(str(t or "")) in ("H", "C", "B")][:6]
    return out


def pace_lines(rs: list[dict], st: dict, course: str) -> list[str]:
    use = {r["horse_id"]: usual([dict(style=s) for s in st.get(r["horse_id"], [])]) for r in rs}
    pc = pace(list(use.values()))
    shp = 0 if kind(course) == "sharp" else 1
    led = [str(r.get("horse")) for r in rs if "F" in st.get(r["horse_id"], [])]
    out = [f"4. PACE: {WHAT[pc]}" if pc else "4. PACE: too many haven't run enough to call it"]
    for r in rs:
        s, k = st.get(r["horse_id"], []), use[r["horse_id"]]
        fit = GRID[pc][shp][k] if pc and k else 0
        out.append(f"  {r.get('horse')}: " + (f"{SAYS[k]}" if k else f"{SAYS[s[0]]} on its only known run" if s else "not known") + (f" [last {len(s)}: {' '.join(s)}]" if len(s) > 1 else "")
                   + (" ✔ set-up suits" if fit > 0 else " ✘ set-up against it" if fit < 0 else ""))
    return out + [f"  Has led before: {', '.join(led) or 'none of them'}"]


def short(rs: list[dict], runs: dict, st: dict, pars: dict, course: str, cod: str, dist: float, every: bool = False) -> list[str]:
    """One line a horse, quickest first: how it races, does the set-up suit, best and last weight-adjusted time AT THIS SORT OF TRACK (every: anywhere)."""
    use = {r["horse_id"]: usual([dict(style=s) for s in st.get(r["horse_id"], [])]) for r in rs}
    pc = pace(list(use.values()))
    shp = 0 if kind(course) == "sharp" else 1
    sec = lambda s: f"{'-' if s < 0 else '+'}{abs(s):.1f}"  # noqa: E731
    lines = []
    for r in rs:
        k, seen = use[r["horse_id"]], st.get(r["horse_id"], [])
        fit = GRID[pc][shp][k] if pc and k else 0
        mine = runs if every else {r["horse_id"]: [x for x in runs.get(r["horse_id"], []) if kind(x["course"]) == kind(course)]}
        s, other = timed(r, mine, pars, cod, dist)
        how = SAYS[k] if k else f"{SAYS[seen[0]]}?" if seen else "not known"
        top = min(s, key=lambda z: z[0]) if s else None
        t = (f"best {sec(top[0])} ({top[1]['course']} {date.fromisoformat(top[1]['day']):%b %y})" + (f", last {sec(s[0][0])} ({s[0][1]['course']})" if s[0] is not top else "")
             + (f" [{other}]" if other else "")) if s else "no time near this trip" + ("" if every else f" at a {kind(course)} track")
        lines.append((not s, bool(other), min((z[0] for z in s), default=0.0), f"  {r.get('horse')}: {how}{' ✔' if fit > 0 else ' ✘' if fit < 0 else ''} · {t}"))
    return [f"  PACE: {WHAT[pc]}" if pc else "  PACE: too many haven't run enough to call it", *[x[-1] for x in sorted(lines, key=lambda x: x[:3])]]


def lastruns(rs: list[dict], runs: dict, st: dict, rows: list[dict], cls, hcap: bool, course: str, cod: str) -> list[str]:
    """Harry 27 Dec: 'record each runner's last 6/7 times'. Every horse's last 7 timed jumps runs, any track, newest first. Seconds against the usual winner of a race
    like today's, over the trip it ran that day (never stretched to another trip), with today's weight. A race is slow or quick by its WINNER, for its own class."""
    use = {r["horse_id"]: usual([dict(style=s) for s in st.get(r["horse_id"], [])]) for r in rs}
    pc, shp, here = pace(list(use.values())), 0 if kind(course) == "sharp" else 1, kind(course)
    now = {c: par(rows, c, cls, hcap and c != "B")[0] for c in KIND}
    own: dict = {}
    out = [f"  PACE: {WHAT[pc]}" if pc else "  PACE: too many haven't run enough to call it"]
    for r in rs:
        k, seen, lbs = use[r["horse_id"]], st.get(r["horse_id"], []), _num(r.get("lbs") or r.get("weight_lbs"))
        fit = GRID[pc][shp][k] if pc and k else 0
        lines, won = [], defaultdict(int)
        for x in runs.get(r["horse_id"], [])[:LAST]:
            key = (x["code"], x["cls"], x["hcap"])
            if key not in own:
                own[key] = par(rows, *key)[0]
            v = x["race"] - own[key]
            how = "slow race" if v > SLOW else "quick race" if v < -SLOW else "normal race"
            s, pos = secs(x, now[x["code"]], x["dist"], lbs), str(x["pos"] or "?")
            won[how] += pos == "1"
            pl = pos if not pos.isdigit() else "WON" if pos == "1" else pos + {"2": "nd", "3": "rd"}.get(pos, "th")
            lines.append(f"    {pl} {'-' if s < 0 else '+'}{abs(s):.1f}{' (too quick to trust)' if s < -ODD * x['dist'] else ''} · {x['course']}{'*' if kind(x['course']) == here else ''} {x['dist'] / 8:.3g}m"
                         f"{'' if x['code'] == cod else ' ' + KIND[x['code']]}, {str(x['going']).split(',')[0].split('(')[0].strip().lower() or '?'}, {date.fromisoformat(x['day']):%b %y} · {how}")
        out.append(f"  {r.get('horse')}: {SAYS[k] if k else SAYS[seen[0]] + '?' if seen else 'not known'}{' ✔' if fit > 0 else ' ✘' if fit < 0 else ''}"
                   + (f" · won {sum(won.values())} of these: {', '.join(f'{n} in a {h}' for h, n in won.items() if n)}" if sum(won.values()) else " · no wins in these" if lines else " · no times"))
        out += lines
    return out


def page(rows: list[dict], rc: dict, st: dict, day: str, going: str = "", brief: bool = False, every: bool = False, last: bool = False) -> str:
    course, cod, dist = _clean(str(rc.get("course") or "")), _code(str(rc.get("type") or "")), ownlive._dist(rc)
    name, rs = str(rc.get("race_name") or ""), ownlive.runners(rc)
    m = re.search(r"(\d)", str(rc.get("race_class") or rc.get("class") or ""))
    cls, ground, hcap = int(m.group(1)) if m else None, going or str(rc.get("going") or ""), "handicap" in name.lower()
    from .nhlive import clock
    out = [f"{'=' * 34}\n{clock(rc)} {course} · {name}", f"{dist / 8:.3g}m · {len(rs)} runners · Class {cls or '?'} · ground {ground or 'not known'}" + (" (yours)" if going else "")]
    g = going5(ground)
    pars = {c: par(rows, c, cls, hcap and c != "B") for c in {cod, "H" if cod == "C" else "B"}}
    if last:
        return "\n".join([f"{clock(rc)} {course} · {name}", out[1], *lastruns(rs, horse_runs(rows, {r["horse_id"] for r in rs}, day), st, rows, cls, hcap, course, cod)])
    if brief:
        runs = horse_runs(rows, {r["horse_id"] for r in rs}, day)
        return "\n".join([f"{clock(rc)} {course} · {name}", out[1], *short(rs, runs, st, {c: p for c, (p, _l) in pars.items()}, course, cod, dist, every)])
    out += ["", *track_times(rows, course, cod, dist, g), "", *similar(rows, course, cod, dist, g, cls), "",
            f"3. THE HORSES: own times against the usual winner of {pars[cod][1]}, {KIND[cod]} (ground, track, class and weight allowed for; best of last {RUNS} in two years)",
            *horses(rs, horse_runs(rows, {r["horse_id"] for r in rs}, day), {c: p for c, (p, _l) in pars.items()}, course, cod, dist), "", *pace_lines(rs, st, course)]
    return "\n".join(out)


def load(hist_path: str, db, day: str) -> list[dict]:
    """The usable race times. Reading them takes minutes, so they're kept for the rest of the day."""
    from .rules import race_time_flags
    f = Path(hist_path).with_name("racetimes.pkl")
    try:
        got = pickle.loads(f.read_bytes())
        if got["made"] == date.today().isoformat():
            return got["rows"]
    except Exception:  # noqa: BLE001 - not there yet, or half written: read them again
        pass
    print("  reading every race time since 2016 (once a day, about 3 minutes)", flush=True)
    rows = ready(race_time_flags(db, tracks=None, source="careers"))
    try:
        tmp = f.with_suffix(".tmp")
        with open(tmp, "wb") as h:
            pickle.dump({"made": date.today().isoformat(), "rows": rows}, h)
        os.replace(tmp, f)
    except OSError as e:
        print(f"  couldn't keep them for next time: {e}", flush=True)
    return rows


def run(hist_path: str, api, day: str, course: str, off: str = "", going: str = "", brief: bool = False, every: bool = False, last: bool = False) -> str:
    from .nhlive import clock
    rcs = [rc for rc in ownlive.cards(api, day) if any(c.strip().lower() in str(rc.get("course") or "").lower() for c in course.split(",")) and "(AW)" not in str(rc.get("course")) and _code(str(rc.get("type") or "")) in KIND]
    rcs = sorted((rc for rc in rcs if not off or clock(rc) == off or clock(rc) == f"{(int(off.split(':')[0]) + 12) % 24:02d}:{off.split(':')[1]}"), key=clock)
    if not rcs:
        return f"No jumps race found at {course} {off} on {day}."
    db = sqlite3.connect(hist_path, timeout=120)
    rows = load(hist_path, db, day)
    print(f"  {len(rows)} races with a time that can be used, {sum(r['course'] in {_clean(str(rc.get('course'))) for rc in rcs} for r in rows)} of them here", flush=True)
    out = [page(rows, rc, styles(db, [r["horse_id"] for r in ownlive.runners(rc)]), day, going, brief, every, last) for rc in rcs]
    db.close()
    top = ["Times = seconds against the usual winner of a race like it, weight, ground and track allowed for. MINUS = QUICKER. ✔ pace suits, ✘ against it"
           + ("" if every else ". ONLY RUNS AT THE SAME SORT OF TRACK COUNT")] if brief else []
    if last:
        top = ["EACH HORSE'S LAST 7 TIMED RUNS, newest first (up to two years). Seconds against the usual winner of a race like today's, with today's weight, ground and track allowed for. MINUS = QUICKER. "
               "* = same sort of track. slow / quick race = how the WINNER's time compared with others in its class. Pulled up, fell or no time that day: not shown"]
    return "\n\n".join(top + out)
