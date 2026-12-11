"""Rain at the racecourse (Open-Meteo, free, no key) and the two tests built on it / on non-runners.

weatherdl: for every GB/IRE course, hourly rain from the archive (2016 ->) and the day-before forecast
(Previous Runs API, 2024 ->), stored per course-day as
  rain_on  = mm that fell 18:00 the night before -> 14:00 race day (after the going was declared)
  rain_48  = mm in the 48 hours to 14:00 race day
  fc_on    = mm the forecast issued the day before said would fall in that same overnight window
"""
from __future__ import annotations

import logging
import math
import re
import time
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
PREVIOUS = "https://previous-runs-api.open-meteo.com/v1/forecast"

# approximate course positions (rain grids are ~10km, so a km or two out doesn't matter)
COURSES = {
    "aintree": (53.476, -2.954), "ascot": (51.415, -0.676), "ayr": (55.462, -4.617), "bangor": (53.003, -2.917),
    "bath": (51.420, -2.410), "beverley": (53.845, -0.448), "brighton": (50.833, -0.115), "carlisle": (54.876, -2.927),
    "cartmel": (54.195, -2.958), "catterick": (54.374, -1.640), "chelmsford": (51.820, 0.500),
    "cheltenham": (51.917, -2.068), "chepstow": (51.647, -2.687), "chester": (53.187, -2.899),
    "doncaster": (53.518, -1.106), "epsom": (51.315, -0.257), "exeter": (50.654, -3.534),
    "fakenham": (52.829, 0.848), "ffoslas": (51.732, -4.236), "fontwell": (50.858, -0.637),
    "goodwood": (50.894, -0.748), "hamilton": (55.776, -4.053), "haydock": (53.478, -2.626),
    "hereford": (52.065, -2.722), "hexham": (54.957, -2.106), "huntingdon": (52.330, -0.211),
    "kelso": (55.612, -2.433), "kempton": (51.414, -0.405), "leicester": (52.606, -1.100),
    "lingfield": (51.164, -0.009), "ludlow": (52.394, -2.737), "marketrasen": (53.390, -0.320),
    "musselburgh": (55.944, -3.065), "newbury": (51.397, -1.302), "newcastle": (55.020, -1.637),
    "newmarket": (52.233, 0.381), "newtonabbot": (50.540, -3.611), "nottingham": (52.947, -1.112),
    "perth": (56.420, -3.420), "plumpton": (50.931, -0.059), "pontefract": (53.693, -1.334),
    "redcar": (54.612, -1.070), "ripon": (54.123, -1.513), "salisbury": (51.068, -1.840),
    "sandown": (51.378, -0.360), "sedgefield": (54.651, -1.448), "southwell": (53.065, -0.957),
    "stratford": (52.183, -1.722), "taunton": (50.998, -3.084), "thirsk": (54.231, -1.353),
    "towcester": (52.130, -0.990), "uttoxeter": (52.896, -1.866), "warwick": (52.279, -1.592),
    "wetherby": (53.922, -1.369), "wincanton": (51.064, -2.414), "windsor": (51.484, -0.632),
    "wolverhampton": (52.600, -2.142), "worcester": (52.197, -2.229), "yarmouth": (52.623, 1.731),
    "greatyarmouth": (52.623, 1.731), "york": (53.940, -1.091),
    # Ireland
    "ballinrobe": (53.634, -9.236), "bellewstown": (53.663, -6.346), "clonmel": (52.360, -7.680),
    "cork": (52.163, -8.548), "curragh": (53.164, -6.817), "downroyal": (54.495, -6.106),
    "downpatrick": (54.320, -5.723), "dundalk": (54.010, -6.400), "fairyhouse": (53.519, -6.453),
    "galway": (53.296, -8.990), "gowranpark": (52.630, -7.059), "kilbeggan": (53.360, -7.500),
    "killarney": (52.050, -9.505), "laytown": (53.680, -6.240), "leopardstown": (53.264, -6.199),
    "limerick": (52.565, -8.716), "listowel": (52.447, -9.483), "naas": (53.209, -6.661),
    "navan": (53.637, -6.690), "punchestown": (53.191, -6.653), "roscommon": (53.630, -8.170),
    "sligo": (54.265, -8.462), "thurles": (52.682, -7.802), "tipperary": (52.478, -8.115),
    "tramore": (52.162, -7.152), "wexford": (52.355, -6.524),
}


def course_key(name: str) -> str | None:
    n = re.sub(r"\(.*?\)", "", str(name or "").lower())
    n = re.sub(r"[^a-z]", "", n.replace("on-dee", "").replace("racecourse", ""))
    n = re.sub(r"^the", "", n).replace("greatyarmouth", "yarmouth")
    for k in sorted(COURSES, key=len, reverse=True):
        if n.startswith(k) or k.startswith(n) and len(n) >= 4:
            return k
    return None


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS weather (course TEXT, day TEXT, rain_on REAL, rain_48 REAL, fc_on REAL,"
               " PRIMARY KEY (course, day))")
    db.commit()


def windows(hours: list[str], mm: list) -> dict:
    """hourly series (local time 'YYYY-MM-DDTHH:MM') -> {day: (overnight 18:00 prev -> 14:00, 48h to 14:00)}"""
    idx = {h: i for i, h in enumerate(hours)}
    days = sorted({h[:10] for h in hours})
    out = {}
    for d in days:
        end = idx.get(f"{d}T14:00")
        if end is None:
            continue
        start = end - 20
        start48 = end - 48
        if start48 < 0:
            continue
        vals = mm[start:end]
        vals48 = mm[start48:end]
        if any(v is None for v in vals):
            continue
        out[d] = (round(sum(vals), 1), round(sum(v or 0 for v in vals48), 1))
    return out


def _get(session, url, params, tries=4):
    for k in range(tries):
        try:
            r = session.get(url, params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(60)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            if k == tries - 1:
                raise
            log.warning("open-meteo retry %s: %s", k + 1, str(e)[:120])
            time.sleep(5 * (k + 1))
    return {}


def _write(db, rows, tries: int = 30) -> None:
    """Other jobs (the late-price download) write to the same database: wait for them instead of crashing."""
    import sqlite3
    for k in range(tries):
        try:
            db.executemany("INSERT OR REPLACE INTO weather VALUES (?,?,?,?,?)", rows)
            db.commit()
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or k == tries - 1:
                raise
            db.rollback()
            time.sleep(10)


def download(hist, start: date, end: date, session=None) -> int:
    import requests
    s = session or requests.Session()
    db = hist.db
    ensure(db)
    n = 0
    for key, (lat, lon) in COURSES.items():
        if key == "greatyarmouth":
            continue
        y = start.year
        while y <= end.year:
            a = max(start, date(y, 1, 1)) - timedelta(days=2)
            b = min(end, date(y, 12, 31))
            have = db.execute("SELECT COUNT(*) FROM weather WHERE course=? AND day BETWEEN ? AND ?",
                              (key, (a + timedelta(days=2)).isoformat(), b.isoformat())).fetchone()[0]
            if have >= (b - a).days - 5:  # already stored (re-run after a crash carries on)
                y += 1
                continue
            try:
                js = _get(s, ARCHIVE, {"latitude": lat, "longitude": lon, "start_date": a.isoformat(),
                                       "end_date": b.isoformat(), "hourly": "precipitation",
                                       "timezone": "Europe/London"})
            except Exception as e:  # noqa: BLE001
                log.warning("archive %s %s: %s", key, y, str(e)[:120])
                y += 1
                continue
            h = js.get("hourly") or {}
            win = windows(h.get("time") or [], h.get("precipitation") or [])
            fc = {}
            if b >= date(2024, 1, 3):
                try:
                    js2 = _get(s, PREVIOUS, {"latitude": lat, "longitude": lon,
                                             "start_date": max(a, date(2024, 1, 1)).isoformat(),
                                             "end_date": b.isoformat(), "hourly": "precipitation_previous_day1",
                                             "timezone": "Europe/London"})
                    h2 = js2.get("hourly") or {}
                    fc = windows(h2.get("time") or [], h2.get("precipitation_previous_day1") or [])
                except Exception as e:  # noqa: BLE001
                    log.warning("forecast %s %s: %s", key, y, str(e)[:120])
            rows = [(key, d, on, r48, fc.get(d, (None,))[0]) for d, (on, r48) in win.items()
                    if a + timedelta(days=2) <= date.fromisoformat(d) <= b]
            _write(db, rows)
            n += len(rows)
            log.info("weather %s %s: %d days", key, y, len(win))
            y += 1
            time.sleep(0.5)
    return n


# ------------------------------------------------------------------ the rain test
SOFT = re.compile(r"soft|heavy|yielding", re.I)


def _good_run(pos, nf, ovr) -> bool:
    return not nf and ((pos is not None and pos <= 3) or (ovr is not None and ovr <= 5))


def collect_rain(hist, codes: str = "HCB") -> list[dict]:
    """Runners with a going preference worked out from their EARLIER runs only, plus rain at the course."""
    from .factors import _bfnorm, _clean_course, code
    from .steamers import PERIODS, _num

    db = hist.db
    ensure(db)
    rain = {(c, d): (on, r48, fc) for c, d, on, r48, fc in db.execute("SELECT course, day, rain_on, rain_48, fc_on FROM weather")}
    bf = {}
    for day, venue, name, p10am, a10am, p10, a10, bsp, won in db.execute(
            "SELECT day, venue, name, p10am, a10am, p10, a10, bsp, won FROM bfhist"):
        bsp = _num(bsp)
        if bsp and bsp > 1:
            am = _num(p10am) if _num(p10am) and _num(a10am) is not None and a10am <= 60 else None
            t10 = _num(p10) if _num(p10) and _num(a10) is not None and a10 <= 10 else None
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (am, t10, bsp, int(won or 0))
    out, cur, hist_runs = [], None, []
    for hid, horse, day, course, typ, going, pos, nf, ovr, hcap in db.execute(
            "SELECT r.horse_id, r.horse, ra.date, ra.course, ra.type, ra.going, r.pos, r.nf, r.ovr, ra.hcap"
            " FROM runs r JOIN races2 ra USING(race_id) WHERE ra.region IN ('GB', 'IRE') ORDER BY r.horse_id, ra.date"):
        if hid != cur:
            cur, hist_runs = hid, []
        c = code(str(typ or ""))
        if c in codes and day >= "2016-01-01":
            ck = course_key(course)
            w = rain.get((ck, day[:10])) if ck else None
            hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
            per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
            if w and hit and per is not None:
                soft = [x for x in hist_runs if x[0]]
                good = [x for x in hist_runs if not x[0]]
                sr = sum(x[1] for x in soft) / len(soft) if len(soft) >= 2 else None
                gr = sum(x[1] for x in good) / len(good) if len(good) >= 2 else None
                if sr is not None and gr is not None and sr >= gr + 0.25:
                    pref = "soft"
                elif sr is not None and gr is not None and gr >= sr + 0.25:
                    pref = "good"
                elif sr is not None and sr >= 0.5 and gr is None:
                    pref = "soft"
                else:
                    pref = "?"
                out.append({"per": per, "pref": pref, "on": w[0], "r48": w[1], "fc": w[2], "going": going or "",
                            "am": hit[0], "p10": hit[1], "bsp": hit[2], "won": hit[3], "hcap": int(hcap or 0)})
        hist_runs.append((bool(SOFT.search(str(going or ""))), _good_run(pos, nf, ovr)))
    return out


def run_rain(hist, codes: str = "HCB") -> str:
    from .steamers import _band
    rows = [r for r in collect_rain(hist, codes) if r["bsp"] <= 50]
    if not rows:
        return "No rain data matched - run weatherdl first (and the factor index / Betfair history)."
    agg: dict = {}
    for r in rows:
        k = (r["per"], _band(r["bsp"]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r["won"]
        a[1] += 1 / r["bsp"]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 80:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] for r in g)
        z = (w - adj) / math.sqrt(max(sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] * (1 - 1 / r["bsp"])
                                          for r in g), 1e-9))
        gam = [r for r in g if r["am"]]
        ram = (sum(((r["am"] - 1) * 0.98) if r["won"] else -1 for r in gam) / len(gam)) if gam else 0.0
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        return f"n{n:<6} vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10am {ram:+.1%} · at BSP {rb:+.1%}"
    out = [f"RAIN AFTER THE GOING WAS DECLARED · {'FLAT' if codes == 'F' else 'JUMPS'} 2016-26",
           "overnight rain = mm from 18:00 the night before to 14:00 race day · going preference from the horse's "
           "EARLIER runs (2+ runs each side, placed/within 5L rate 25 points better on one side)",
           "'vs same price' >1 = wins more than its price says · ROI at the Betfair 10am price and at BSP", ""]
    buckets = ((0, 2, "dry (<2mm)"), (2, 10, "2-10mm"), (10, 20, "10-20mm"), (20, 999, "20mm+"))
    out.append("ACTUAL OVERNIGHT RAIN × the horse's going preference:")
    for lo, hi, lab in buckets:
        g = [r for r in rows if lo <= r["on"] < hi]
        out.append(f"  {lab}")
        for pref in ("soft", "good", "?"):
            out.append(f"    {pref + ' horse' if pref != '?' else 'no clear preference':20} "
                       + block([r for r in g if r["pref"] == pref]))
    fc = [r for r in rows if r["fc"] is not None]
    out += ["", f"FORECAST THE DAY BEFORE (what you'd have known when betting; 2024 on, {len(fc):,} runners):"]
    for lo, hi, lab in buckets:
        g = [r for r in fc if lo <= r["fc"] < hi]
        out.append(f"  forecast {lab}")
        for pref in ("soft", "good"):
            out.append(f"    {pref} horse            " + block([r for r in g if r["pref"] == pref]))
    from .steamers import PERIODS
    out += ["", "SOFT HORSES AFTER 10mm+ OVERNIGHT, by period / handicap:"]
    g = [r for r in rows if r["on"] >= 10 and r["pref"] == "soft"]
    for i, (pname, _a, _b) in enumerate(PERIODS):
        out.append(f"  {pname}  " + block([r for r in g if r["per"] == i]))
    out.append("  handicaps " + block([r for r in g if r["hcap"]]))
    out.append("  non-hcap  " + block([r for r in g if not r["hcap"]]))
    out += ["", "GOOD-GROUND HORSES AFTER 10mm+ OVERNIGHT (lay / avoid?), by period:"]
    g = [r for r in rows if r["on"] >= 10 and r["pref"] == "good"]
    for i, (pname, _a, _b) in enumerate(PERIODS):
        out.append(f"  {pname}  " + block([r for r in g if r["per"] == i]))
    return "\n".join(out)


# ------------------------------------------------------------------ non-runners changing the pace
def run_nr(hist, codes: str = "HCB") -> str:
    """Races where a habitual FRONT-RUNNER was a non-runner (Betfair 'REMOVED'), vs races where none was.
    Usual style = from the horse's last 6 race comments before that day. Prices: Betfair 10-min (actual off) + BSP."""
    from .factors import _bfnorm, _clean_course, code
    from .pace import SCORE
    from .steamers import PERIODS, _band, _num

    db = hist.db
    styles: dict = {}
    for horse, day, style in db.execute("SELECT r.horse, ra.date, r.style FROM runs r JOIN races2 ra USING(race_id)"
                                        " WHERE r.style IS NOT NULL ORDER BY ra.date"):
        styles.setdefault(_bfnorm(horse or ""), []).append((day[:10], style))

    def usual(name, day):
        lst = [s for d, s in styles.get(_bfnorm(name), []) if d < day][-6:]
        lst = [s for s in lst if s in SCORE]
        if len(lst) < 2:
            return None
        avg = sum(SCORE[s] for s in lst) / len(lst)
        return "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
    kind = {}
    for day, course, typ in db.execute("SELECT date, course, type FROM races2 WHERE date >= '2016-01-01'"):
        kind[(day[:10], _bfnorm(_clean_course(course or "")))] = code(str(typ or ""))
    mk: dict = {}
    for mid, day, venue, name, p10, a10, bsp, won in db.execute(
            "SELECT market_id, day, venue, name, p10, a10, bsp, won FROM bflate"):
        mk.setdefault(mid, []).append((day, venue, name, _num(p10), _num(a10), _num(bsp), int(won if won is not None else 0)))
    rows = []
    for runners in mk.values():
        day, venue = runners[0][0], runners[0][1]
        if kind.get((day, _bfnorm(venue))) not in tuple(codes):
            continue
        per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        ran = [r for r in runners if r[6] >= 0 and r[5] and r[5] > 1]
        nrs = [r for r in runners if r[6] == -1]
        if per is None or len(ran) < 4 or sum(r[6] == 1 for r in ran) != 1:
            continue
        nr_f = sum(usual(r[2], day) == "F" for r in nrs)
        ran_f = sum(usual(r[2], day) == "F" for r in ran)
        for r in ran:
            st = usual(r[2], day)
            p10 = r[3] if r[3] and r[4] is not None and r[4] <= 5 else None
            rows.append({"per": per, "st": st, "nr_f": nr_f, "ran_f": ran_f, "had_nr": bool(nrs),
                         "p10": p10, "bsp": r[5], "won": r[6]})
    rows = [r for r in rows if r["bsp"] <= 50]
    if not rows:
        return "No late-price files with non-runners yet - let bfhistdl --late run."
    agg: dict = {}
    for r in rows:
        k = (r["per"], _band(r["bsp"]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r["won"]
        a[1] += 1 / r["bsp"]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 60:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] for r in g)
        g10 = [r for r in g if r["p10"]]
        r10 = (sum(((r["p10"] - 1) * 0.98) if r["won"] else -1 for r in g10) / len(g10)) if g10 else 0.0
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        return f"n{n:<6} vs same price {w / adj:.2f} · ROI at 10-min {r10:+.1%} · at BSP {rb:+.1%}"
    out = [f"NON-RUNNERS CHANGING THE PACE · {'FLAT' if codes == 'F' else 'JUMPS'} · {len(rows):,} runners from the "
           "late-price files so far", "front-runner = usual style F from its last 6 race comments", ""]
    for lab, f in (("a FRONT-RUNNER came out, NONE left in the race", lambda r: r["nr_f"] >= 1 and r["ran_f"] == 0),
                   ("a front-runner came out, others still run", lambda r: r["nr_f"] >= 1 and r["ran_f"] >= 1),
                   ("non-runners, but no front-runner among them", lambda r: r["had_nr"] and r["nr_f"] == 0),
                   ("no non-runners", lambda r: not r["had_nr"])):
        g = [r for r in rows if f(r)]
        out.append(lab)
        for st, name in (("H", "held up"), ("M", "mid-division"), ("P", "prominent"), ("F", "front-runner")):
            out.append(f"  {name:13} " + block([r for r in g if r["st"] == st]))
    return "\n".join(out)
