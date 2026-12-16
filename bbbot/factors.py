"""Harry's handicapping rules as testable factors.

Step 1 (index): flatten careers + history into slim tables (races2, runs, hotlist).
Step 2 (test):  walk every horse's runs in date order; for each NH run in the history window, work out
                the factors from its EARLIER runs only, then score each factor bucket against BSP
                (A/E, capped ROI, and first half vs second half of the year so we only keep what repeats).
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from datetime import date, timedelta

from .careers import unpack
from .courses import group as track_group
from .fences import ERR as JUMP_ERR
from .history import _f, _going, stats
from .pace import style_of_comment

log = logging.getLogger(__name__)

EASY = re.compile(r"eased|readily|cosily|hands and heels|unextended|plenty in hand|comfortably|easily", re.I)
TRAVEL = re.compile(r"travell?(?:ed|ing) (?:well|strongly|best|easily|powerfully|smoothly|comfortably|nicely)"
                    r"|cruis(?:ed|ing)|going (?:well|easily|best|strongly)|still on the bridle|on the bridle"
                    r"|looked (?:a threat|dangerous|the winner|likely)|held every chance going well", re.I)
STAYED = re.compile(r"stayed on|kept on|ran on", re.I)


_GRADE = re.compile(r"\b(?:grade|group|g)\s*([123])\b", re.I)


def grade_of(rc: dict) -> str:
    """'Grade 1/2/3', 'Listed' or '' from the pattern field or the race name."""
    for txt in (rc.get("pattern"), rc.get("race_name")):
        t = str(txt or "")
        m = _GRADE.search(t)
        if m:
            return f"Grade {m.group(1)}"
        if "listed" in t.lower():
            return "Listed"
    return ""


def race_type(name: str, hcap: bool) -> str:
    """Rough race type from the race name."""
    n = (name or "").lower()
    for key, label in (("hunter", "hunters'"), ("conditional", "conditional jockeys'"), ("amateur", "amateur riders'"),
                       ("veteran", "veterans'"), ("mares", "mares'"), ("juvenile", "juvenile")):
        if key in n:
            return label
    if hcap:
        return "novices' handicap" if "novice" in n else "open handicap"
    if "beginner" in n:
        return "beginners'"
    if "novice" in n:
        return "novices'"
    if "maiden" in n:
        return "maiden"
    if "flat race" in n or "bumper" in n or "nh flat" in n:
        return "bumper"
    return "other non-handicap"


def code(rtype: str) -> str:
    t = (rtype or "").lower()
    if "chase" in t:
        return "C"
    if "hurdle" in t:
        return "H"
    if "nh flat" in t or "bumper" in t:
        return "B"
    return "F"


def _pos(p):
    s = str(p or "").strip()
    return int(s) if s.isdigit() else None


def _num(x):
    try:
        return float(str(x).replace("lbs", "").strip())
    except (TypeError, ValueError):
        return None


def _dist(rc):
    y = _f(rc.get("dist_y"))
    return round(y / 220, 1) if y else _f(str(rc.get("dist_f") or "").rstrip("f"))


# ---------------------------------------------------------------- step 1: index
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS races2 (race_id TEXT PRIMARY KEY, date TEXT, off TEXT, course TEXT, type TEXT,"
    " hcap INTEGER, going TEXT, dist REAL, cls TEXT, region TEXT, field INTEGER, wmax REAL, wmin REAL, in_hist INTEGER,"
    " rtype TEXT, grade TEXT)",
    "CREATE TABLE IF NOT EXISTS runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, btn REAL,"
    " ovr REAL, rating REAL, rpr REAL, bsp REAL, wt REAL, age INTEGER, style TEXT, easy INTEGER, err INTEGER,"
    " trav INTEGER, stayed INTEGER, trainer_id TEXT, jockey_id TEXT, headgear TEXT, sp REAL,"
    " claim REAL, draw INTEGER, PRIMARY KEY (race_id, horse_id))",
]


def _add_race(db, rc: dict, in_hist: int) -> None:
    rid = rc.get("race_id")
    runners = rc.get("runners") or []
    if not rid or not runners:
        return
    wts = [w for w in (_num(r.get("weight_lbs")) for r in runners) if w]
    name = str(rc.get("race_name") or "").lower()
    db.execute("INSERT OR IGNORE INTO races2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)", (
        rid, rc.get("date") or str(rc.get("off_dt") or "")[:10], str(rc.get("off_dt") or rc.get("off") or ""),
        rc.get("course"), rc.get("type"), int("handicap" in name or "h'cap" in name), rc.get("going"), _dist(rc),
        str(rc.get("class") or ""), str(rc.get("region") or "").upper(), len(runners),
        max(wts) if wts else None, min(wts) if wts else None,
        race_type(name, "handicap" in name or "h'cap" in name), grade_of(rc)))
    if in_hist:
        db.execute("UPDATE races2 SET in_hist=1 WHERE race_id=?", (rid,))
    for r in runners:
        c = r.get("comment") or ""
        p = _pos(r.get("position"))
        db.execute("INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            rid, r.get("horse_id"), r.get("horse"), p, int(p is None), _num(r.get("btn")), _num(r.get("ovr_btn")),
            _num(r.get("or")), _num(r.get("rpr") or r.get("performance_rating")), _f(r.get("bsp")), _num(r.get("weight_lbs")), _num(r.get("age")),
            style_of_comment(c), int(bool(EASY.search(c))), int(bool(JUMP_ERR.search(c))),
            int(bool(TRAVEL.search(c))), int(bool(STAYED.search(c))), r.get("trainer_id"), r.get("jockey_id"),
            r.get("headgear") or "", _f(r.get("sp_dec")), _num(r.get("jockey_claim_lbs")), _num(r.get("draw"))))


def build_index(hist) -> dict:
    db = hist.db
    # wait (up to 2 min) for other readers/writers instead of dying half-built (14 Dec: 'database is locked')
    db.execute("PRAGMA busy_timeout = 120000")
    for t in ("runs", "races2"):  # rebuild from scratch so rule changes (comment phrases etc.) apply
        db.execute(f"DROP TABLE IF EXISTS {t}")
    for s in SCHEMA:
        db.execute(s)
    n = 0
    for _day, rc in hist.races():
        _add_race(db, rc, 1)
        n += 1
    hist_n = n
    # Read careers by rowid and pick the column that actually holds the races (compressed bytes or JSON
    # text), so an older table with a different column order still works.
    from .oldraces import races as old_races
    for rc in old_races(hist):
        _add_race(db, rc, 0)
        n += 1
    kinds: dict = {}
    try:
        cols = [r[1] for r in db.execute("PRAGMA table_info(careers)")]
        kinds = {"columns": ",".join(cols)}
        rowids = [r[0] for r in db.execute("SELECT rowid FROM careers")]
    except Exception:  # noqa: BLE001 - careers not downloaded yet
        rowids = []
    bad = 0
    for rid in rowids:
        row = db.execute("SELECT * FROM careers WHERE rowid=?", (rid,)).fetchone()
        raw = next((v for v in (row or ()) if isinstance(v, (bytes, bytearray))
                    or (isinstance(v, str) and v.lstrip().startswith("["))), None)
        try:
            races = unpack(raw) if raw is not None else None
        except Exception:  # noqa: BLE001 - one damaged record shouldn't stop the lot
            races = None
        if not isinstance(races, list):
            bad += 1
            continue
        for rc in races:
            if isinstance(rc, dict):
                _add_race(db, rc, 0)
                n += 1
    db.commit()
    db.execute("CREATE INDEX IF NOT EXISTS runs_h ON runs(horse_id)")
    db.execute("DROP TABLE IF EXISTS rx")
    db.execute("CREATE TABLE rx AS SELECT race_id, horse_id, RANK() OVER (PARTITION BY race_id ORDER BY"
               " COALESCE(bsp, 1e9)) AS brank FROM runs")
    db.execute("CREATE INDEX rx_i ON rx(race_id, horse_id)")
    # next run of every horse (for hot form), dated so we never peek past the target race
    db.execute("DROP TABLE IF EXISTS hotlist")
    db.execute("""CREATE TABLE hotlist AS
        SELECT race_id, horse_id, ndate, (npos BETWEEN 1 AND 3 OR nbtn <= 3) AS good, pos, pdate, rating FROM (
          SELECT r.race_id, r.horse_id, r.pos, r.rating, ra.date AS rdate,
                 LEAD(ra.date) OVER w AS ndate, LEAD(r.pos) OVER w AS npos, LEAD(r.ovr) OVER w AS nbtn,
                 LAG(ra.date) OVER w AS pdate
          FROM runs r JOIN races2 ra USING(race_id)
          WINDOW w AS (PARTITION BY r.horse_id ORDER BY ra.date, ra.off))
        WHERE pos BETWEEN 1 AND 4 AND ndate IS NOT NULL""")
    db.execute("CREATE INDEX hot_i ON hotlist(race_id)")
    # each runner's usual running style BEFORE each race (for pace setup of the whole field)
    db.execute("DROP TABLE IF EXISTS pstyle")
    db.execute("CREATE TABLE pstyle (race_id TEXT, horse_id TEXT, style TEXT)")
    score = {"F": 1, "P": 2, "M": 3, "H": 4}
    cur_h, past = None, []
    batch = []
    read = db.cursor()  # stream (a 1GB server can't hold every run in memory at once)
    for rid, hid, st in read.execute("SELECT r.race_id, r.horse_id, r.style FROM runs r JOIN races2 ra USING(race_id)"
                                     " WHERE r.horse_id IS NOT NULL ORDER BY r.horse_id, ra.date, ra.off"):
        if hid != cur_h:
            cur_h, past = hid, []
        if len(past) >= 2:
            avg = sum(score[x] for x in past[-6:]) / len(past[-6:])
            batch.append((rid, hid, "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"))
        if st in score:
            past = (past + [st])[-6:]
        if len(batch) >= 50000:
            db.executemany("INSERT INTO pstyle VALUES (?,?,?)", batch)
            batch = []
    db.executemany("INSERT INTO pstyle VALUES (?,?,?)", batch)
    db.execute("CREATE INDEX pstyle_i ON pstyle(race_id)")
    # who rides for each yard, day by day (Harry: the stable's pecking order of jockeys)
    db.execute("DROP TABLE IF EXISTS tj_day")
    db.execute("""CREATE TABLE tj_day AS SELECT r.trainer_id AS tid, r.jockey_id AS jid, ra.date AS date, COUNT(*) AS n
        FROM runs r JOIN races2 ra USING(race_id) WHERE r.trainer_id IS NOT NULL AND r.jockey_id IS NOT NULL
        GROUP BY 1, 2, 3""")
    db.execute("CREATE INDEX tj_day_i ON tj_day(tid, date)")
    # where every trainer and jockey had rides each day (meetings) - indexed so the per-runner check is instant
    db.execute("DROP TABLE IF EXISTS plan_day")
    db.execute("""CREATE TABLE plan_day AS
        SELECT DISTINCT 'T' AS who, r.trainer_id AS id, ra.date AS date, ra.course AS course
          FROM runs r JOIN races2 ra USING(race_id) WHERE r.trainer_id IS NOT NULL
        UNION SELECT DISTINCT 'J', r.jockey_id, ra.date, ra.course
          FROM runs r JOIN races2 ra USING(race_id) WHERE r.jockey_id IS NOT NULL""")
    db.execute("CREATE INDEX plan_day_i ON plan_day(who, id, date)")
    for who in ("trainer", "jockey"):
        db.execute(f"DROP TABLE IF EXISTS {who}_day")
        db.execute(f"""CREATE TABLE {who}_day AS SELECT r.{who}_id AS id, ra.date AS date, COUNT(*) AS n,
            SUM(r.pos = 1) AS w, SUM(r.pos BETWEEN 1 AND 3 OR r.ovr <= 5) AS g
            FROM runs r JOIN races2 ra USING(race_id) WHERE r.{who}_id IS NOT NULL GROUP BY 1, 2""")
        db.execute(f"CREATE INDEX {who}_day_i ON {who}_day(id, date)")
    db.commit()
    _build_sires(hist)
    races = db.execute("SELECT COUNT(*) FROM races2").fetchone()[0]
    runs = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return {"history_races": hist_n, "race_records": n, "races": races, "runs": runs,
            "career_types": kinds, "unreadable": bad}


SIRE_CUTOFF = "2025-03-01"  # sire stats from the training years only, so the 2026 exam stays unseen


def _build_sires(hist) -> None:
    """horsesire: horse -> sire (results history + stored Pro racecards). sirestat: each sire's stock over hurdles
    vs fences (runs, wins, good runs) before SIRE_CUTOFF - Harry's 'strong jumps pedigree even if hurdle form is
    modest'."""
    import json
    import zlib
    db = hist.db
    sires: dict = {}
    try:
        for _day, rc in hist.races():
            for rn in rc.get("runners") or []:
                if rn.get("horse_id") and rn.get("sire"):
                    sires[rn["horse_id"]] = rn["sire"]
    except Exception:  # noqa: BLE001
        log.exception("sires from history")
    try:
        for (raw,) in db.execute("SELECT raw FROM cards"):
            rc = json.loads(zlib.decompress(raw))
            for rn in rc.get("runners") or []:
                if rn.get("horse_id") and rn.get("sire"):
                    sires.setdefault(rn["horse_id"], rn["sire"])
    except Exception:  # noqa: BLE001 - no cards table
        pass
    db.execute("DROP TABLE IF EXISTS horsesire")
    db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    db.executemany("INSERT INTO horsesire VALUES (?,?)", list(sires.items()))
    agg: dict = {}
    for hid, typ, pos, ovr in db.execute("SELECT r.horse_id, ra.type, r.pos, r.ovr FROM runs r JOIN races2 ra"
                                         " USING(race_id) WHERE ra.date < ?", (SIRE_CUTOFF,)):
        sire = sires.get(hid)
        c = code(typ or "")
        if not sire or c not in "HCF":
            continue
        a = agg.setdefault(sire, [0, 0, 0, 0, 0, 0, 0])  # hurdle n/w/good, chase n/w/good, flat n
        if c == "F":
            a[6] += 1
            continue
        k = 0 if c == "H" else 3
        a[k] += 1
        a[k + 1] += pos == 1
        a[k + 2] += (pos is not None and pos <= 3) or (ovr is not None and ovr <= 5)
    db.execute("DROP TABLE IF EXISTS sirestat")
    db.execute("CREATE TABLE sirestat (sire TEXT PRIMARY KEY, hn INT, hw INT, hg INT, cn INT, cw INT, cg INT, fn INT)")
    db.executemany("INSERT INTO sirestat VALUES (?,?,?,?,?,?,?,?)", [(k, *v) for k, v in agg.items()])
    db.commit()
    log.info("sires: %d horses, %d sires", len(sires), len(agg))


_TABLES: dict = {}


def _has_table(db, name: str) -> bool:
    k = (id(db), name)
    if k not in _TABLES:
        _TABLES[k] = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())
    return _TABLES[k]


def _sire_fences(db, t) -> str:
    """Is this horse's sire's stock better over fences than hurdles? (good-run rate, 40+ runs each way)"""
    try:
        sire = t.get("sire") or (db.execute("SELECT sire FROM horsesire WHERE horse_id=?", (t["horse_id"],))
                                 .fetchone() or [None])[0]
        if not sire:
            return "unknown sire"
        r = db.execute("SELECT hn, hg, cn, cg FROM sirestat WHERE sire=?", (sire,)).fetchone()
    except Exception:  # noqa: BLE001 - index not rebuilt yet
        return "unknown sire"
    if not r or r[0] < 40 or r[2] < 40:
        return "sire: too few runs"
    ratio = (r[3] / r[2]) / max(r[1] / r[0], 1e-6)
    return "sire better over fences" if ratio >= 1.15 else "sire worse over fences" if ratio <= 0.87 else "sire same"


_SIRE_KIND: dict = {}


def sire_kind(db, sire) -> str:
    """'jumps sire' (80%+ of his stock's runs are over jumps), 'flat sire' (40% or less), 'dual', or 'unknown'.
    A jumps sire whose stock are GOOD over fences (top-third chase good-run rate) is a 'chase sire'."""
    if not sire:
        return "unknown"
    if sire in _SIRE_KIND:
        return _SIRE_KIND[sire]
    try:
        r = db.execute("SELECT hn, cn, cg, fn FROM sirestat WHERE sire=?", (sire,)).fetchone()
    except Exception:  # noqa: BLE001 - old index
        r = None
    kind = "unknown"
    if r and (r[0] + r[1] + (r[3] or 0)) >= 60:
        share = (r[0] + r[1]) / (r[0] + r[1] + (r[3] or 0))
        kind = "jumps sire" if share >= 0.8 else "flat sire" if share <= 0.4 else "dual"
        if kind == "jumps sire" and r[1] >= 60 and r[2] / r[1] >= 0.40:
            kind = "chase sire"
    if len(_SIRE_KIND) > 50000:
        _SIRE_KIND.clear()
    _SIRE_KIND[sire] = kind
    return kind


def _field_kinds(db, t) -> list[str]:
    """Sire kinds of the OTHER runners: live from the card (t['field_sires']), backtest from the index."""
    if t.get("field_sires") is not None:
        return [sire_kind(db, s) for h, s in t["field_sires"] if h != t["horse_id"]]
    try:
        rows = db.execute("SELECT hs.sire FROM runs r LEFT JOIN horsesire hs USING(horse_id) WHERE r.race_id=?"
                          " AND r.horse_id<>?", (t["race_id"], t["horse_id"])).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [sire_kind(db, s) for (s,) in rows]


def usual_style(prev: list[dict]) -> str | None:
    """A horse's usual running style from its last 6 styled runs (2+ needed) - the rule pstyle uses."""
    score = {"F": 1, "P": 2, "M": 3, "H": 4}
    past = [p.get("style") for p in prev if p.get("style") in score][-6:]
    if len(past) < 2:
        return None
    avg = sum(score[x] for x in past) / len(past)
    return "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"


# ---------------------------------------------------------------- step 2: factors
def _good(run) -> bool:
    return (run["pos"] is not None and run["pos"] <= 3) or (run["ovr"] is not None and run["ovr"] <= 5)


def _poor(run) -> bool:
    return run["nf"] or (run["ovr"] is not None and run["ovr"] > 10)


def _bucket(v, edges, labels):
    if v is None:
        return None
    for e, lab in zip(edges, labels):
        if v <= e:
            return lab
    return labels[-1]


def hot_score(db, race_id, horse_id, before: str):
    rows = db.execute("SELECT good FROM hotlist WHERE race_id=? AND horse_id<>? AND ndate<?",
                      (race_id, horse_id, before)).fetchall()
    return (sum(r[0] or 0 for r in rows) / len(rows), len(rows)) if len(rows) >= 2 else (None, 0)


def _form(db, table: str, who, day: str, days: int):
    """(runs, wins, good) for a trainer/jockey in the `days` before `day` (never including it)."""
    if not who:
        return 0, 0, 0
    start = date.fromordinal(date.fromisoformat(day).toordinal() - days).isoformat()
    r = db.execute(f"SELECT SUM(n), SUM(w), SUM(g) FROM {table} WHERE id=? AND date>=? AND date<?",
                   (who, start, day)).fetchone()
    return tuple(x or 0 for x in r)


def _class_band(c) -> str:
    n = _cls(c)
    if n is None:
        return "?"
    return "Class 1-2" if n <= 2 else "Class 3" if n == 3 else "Class 4" if n == 4 else "Class 5-7"


def _cls(c):
    m = re.search(r"(\d)", str(c or ""))
    return int(m.group(1)) if m else None


def factors_for(db, t: dict, prev: list[dict]) -> dict:
    """t = target run; prev = this horse's earlier runs (oldest first). Only past info is used."""
    f: dict = {}
    c = code(t["type"])
    same = [p for p in prev if code(p["type"]) == c]
    # "nh" = runs in the same sphere as today (jumps for a jumps race, Flat/AW for a Flat race)
    nh = [p for p in prev if (code(p["type"]) in "HCB") == (c in "HCB")]
    last = prev[-1] if prev else None
    tday = date.fromisoformat(t["date"])
    g_now = _going(t["going"])
    grp = track_group(t["course"], t["type"])

    # freshness
    if last:
        d = (tday - date.fromisoformat(last["date"])).days
        f["days since run"] = _bucket(d, [14, 30, 60, 120, 250], ["≤14", "15-30", "31-60", "61-120", "121-250", "250+"])
        if d <= 14:  # Harry (intent): turned out quickly - to cash in on a good run, or after a poor one?
            f["INTENT quick return (≤14 days)"] = "after a good run" if _good(last) else "after a poor run"
    else:
        f["days since run"] = "debut"

    # last-time-out winner (Harry: avoid unless hot form)
    if last:
        f["won LTO"] = "yes" if last["pos"] == 1 else "no"

    # well handicapped? Racing Post Ratings the horse has RUN to (past runs only) vs today's official mark
    if t["hcap"] and t["rating"]:
        rp = [p["rpr"] for p in same if p.get("rpr")]
        if rp:
            cuts, labs = [-10, -4, 3, 9], ["10+ below", "4-9 below", "within 3", "4-9 above", "10+ above"]
            f["best RPR last 3 vs OR"] = _bucket(max(rp[-3:]) - t["rating"], cuts, labs)
            f["last RPR vs OR"] = _bucket(rp[-1] - t["rating"], cuts, labs)
            f["best RPR ever vs OR"] = _bucket(max(rp) - t["rating"], cuts, labs)
            if len(rp) >= 3:
                tr = rp[-1] - max(rp[-3:-1])
                f["RPR trend (last vs 2 before)"] = "up 5+" if tr >= 5 else "down 5+" if tr <= -5 else "steady"

    # handicap mark vs last winning mark, and ceiling
    if t["hcap"] and t["rating"]:
        wins = [p for p in same if p["pos"] == 1 and p["rating"]]
        if wins:
            diff = t["rating"] - wins[-1]["rating"]
            f["mark vs last win"] = _bucket(diff, [-7, -1, 3, 9], ["7+ below", "1-6 below", "-0/+3", "+4-9", "10+ above"])
            months = (tday - date.fromisoformat(wins[-1]["date"])).days / 30.4
            if diff <= 0:
                f["below win mark, win age"] = "≤18m" if months <= 18 else ">18m"
            # Harry: was the race it last WON (off that mark) a hot race? A hot win = a mark it can really win off
            whs, _wn = hot_score(db, wins[-1]["race_id"], t["horse_id"], t["date"])
            if whs is not None:
                band = ("below/on" if diff <= 3 else "above")
                f["WIN MARK × win race hot"] = f"{band} win mark, {'hot' if whs >= 0.5 else 'cold'} win"
            # Harry (Heart Over Head): below the winning mark, but how has it run SINCE that win? Never close since
            # = the drop is deserved, not a chance
            lw = max(i for i, p in enumerate(same) if p is wins[-1])
            since = same[lw + 1:]
            if since:
                best = min((p["ovr"] for p in since if p["ovr"] is not None and not p["nf"]), default=None)
                how = ("ran well since (top 3/≤5L)" if any(_good(p) for p in since) else
                       "close-ish since (≤10L)" if best is not None and best <= 10 else "never close since (10L+)")
                n = "1 run" if len(since) == 1 else "2-3 runs" if len(since) <= 3 else "4+ runs"
                band = "below win mark" if diff < 0 else "on/above win mark"
                f["SINCE LAST WIN × mark"] = f"{band}, {how}"
                f["SINCE LAST WIN × runs"] = f"{n} since, {how}"
                # Harry: is the 'never close since, then wins off a lower mark' pattern the lower-grade fiddle?
                cb = "Ireland" if str(t.get("region", "")).upper() == "IRE" else _class_band(t.get("cls"))
                f["SINCE LAST WIN × class"] = f"{how.split(' (')[0]}, {cb}"
                # ...and how far the mark has come down since
                f["SINCE LAST WIN × mark drop"] = (f"{how.split(' (')[0]}, mark "
                                                   + ("dropped 7lb+" if diff <= -7 else "dropped 1-6lb" if diff < 0
                                                      else "not dropped"))
            ceil = max(p["rating"] for p in wins)
            f["vs ceiling"] = _bucket(t["rating"] - ceil, [-5, 0, 5], ["5+ below", "0-5 below", "1-5 above", "6+ above"])
        else:
            f["mark vs last win"] = "never won"

    # exposure
    hc = sum(1 for p in same if p["hcap"])
    if t["hcap"]:
        f["handicap runs"] = _bucket(hc, [0, 3, 8, 15], ["first", "1-3", "4-8", "9-15", "16+"])
        # Harry (trainer intent): the handicap debut after its qualifying runs - did it show anything, or was it
        # 'kept quiet' (all beaten a long way) to get a lenient mark?
        if hc == 0 and len(same) >= 3:
            q = same[-3:]
            quiet = all((p["ovr"] is None or p["ovr"] > 15) and p["pos"] != 1 for p in q)
            f["INTENT handicap debut after qualifying"] = ("3+ runs, all beaten 15L+ (kept quiet?)" if quiet
                                                          else "3+ runs, showed something")
        r4 = [p["rating"] for p in same[-4:] if p["rating"]]  # RPR isn't in this feed: use the official rating
        if len(r4) == 4 and t["rating"]:
            if max(r4 + [t["rating"]]) - min(r4 + [t["rating"]]) <= 4:
                f["plateau (OR, last 4 + today)"] = "stuck within 4lb"
            elif t["rating"] > max(r4):
                f["plateau (OR, last 4 + today)"] = "rising (career-high mark)"
            elif t["rating"] < min(r4):
                f["plateau (OR, last 4 + today)"] = "falling (lowest of last 5)"
            else:
                f["plateau (OR, last 4 + today)"] = "moving"
        if t["age"] and t["age"] >= 10:
            f["age 10+ in handicap"] = "yes"

    # performance vs market expectation (last 3 runs)
    pve = [p["pve"] for p in prev[-3:] if p.get("pve") is not None]
    if len(pve) >= 2:
        f["beat market expectation (last 3)"] = _bucket(sum(pve) / len(pve), [-0.15, -0.03, 0.03, 0.15],
                                                         ["well below", "below", "as expected", "above", "well above"])

    # hot form of last race (close to them, or behind an easy winner)
    if last:
        hs, _n = hot_score(db, last["race_id"], t["horse_id"], t["date"])
        if hs is not None:
            close = (last["ovr"] is not None and last["ovr"] <= 5) or last["easy_winner"]
            hot = "hot" if hs >= 0.5 else "cold"
            f["LTO race hot × close"] = f"{hot}, {'close' if close else 'beaten far'}"
            if last["pos"] == 1:
                f["won LTO × hot"] = hot
        # Harry: WHY did it beat horses who franked the form? Were they fresh that day (needed the run), and has
        # the handicapper since caught up with ours?
        if last["pos"] and last["pos"] <= 3:
            try:
                fr = db.execute("SELECT h.pdate, ra.date FROM hotlist h JOIN races2 ra USING(race_id) WHERE"
                                " h.race_id=? AND h.horse_id<>? AND h.ndate<? AND h.good=1 AND h.pos>?",
                                (last["race_id"], t["horse_id"], t["date"], last["pos"])).fetchall()
            except Exception:  # noqa: BLE001 - index not rebuilt with the new columns yet
                fr = []
            if fr:
                fresh = sum(1 for pd, rd in fr if not pd
                            or (date.fromisoformat(rd) - date.fromisoformat(pd)).days >= 60)
                who = ("all fresh that day" if fresh == len(fr) else "some fresh" if fresh else "all fit that day")
                mk = ""
                if t["rating"] and last["rating"] and t["hcap"]:
                    up = t["rating"] - last["rating"]
                    mk = ", mark up 5lb+" if up >= 5 else ", mark up 1-4lb" if up >= 1 else ", mark same/down"
                f["BEAT FRANKERS × why"] = who + mk

    # Harry: the horse's OWN record fresh (first run back after 60+ days) - goes well fresh, or needs a run?
    comebacks = []  # (index in nh, good, won, improved next time)
    for k in range(1, len(nh)):
        gap = (date.fromisoformat(nh[k]["date"]) - date.fromisoformat(nh[k - 1]["date"])).days
        if gap >= 60:
            good_k = _good(nh[k])
            nxt = nh[k + 1] if k + 1 < len(nh) else None
            comebacks.append((k, good_k, nh[k]["pos"] == 1, bool(nxt) and not good_k and _good(nxt)))

    def fresh_label(cbs):
        if not cbs:
            return "no previous comeback"
        if any(w for _k, _g, w, _i in cbs):
            return "has WON fresh"
        if any(g for _k, g, _w, _i in cbs):
            return "placed fresh"
        if any(i for _k, _g, _w, i in cbs):
            return "poor fresh, improved next time (needs a run)"
        return "poor fresh, didn't improve" if len(cbs) == 1 else "never good fresh (2+ tries)"
    if last:
        away = (tday - date.fromisoformat(last["date"])).days
        if away >= 60:
            f["FRESH today × own fresh record"] = fresh_label(comebacks)
        elif nh and comebacks and comebacks[-1][0] == len(nh) - 1 and _poor(nh[-1]):
            # flopped on its comeback last time: worrying if it usually goes well fresh, fine if it needs a run
            f["COMEBACK FLOP LTO × fresh record"] = fresh_label(comebacks[:-1])

    # Harry: 2nd run back - "they'll get fitter, but I want to see them TRAVEL on the comeback and just fall off
    # near the end". Comeback run = last run after 60+ days off; trav = comment says travelled well / cruised.
    if len(nh) >= 2 and (tday - date.fromisoformat(nh[-1]["date"])).days < 60 and (
            date.fromisoformat(nh[-1]["date"]) - date.fromisoformat(nh[-2]["date"])).days >= 60:
        cb = nh[-1]
        f["2ND RUN BACK × comeback run"] = ("ran well" if _good(cb) else
                                           "travelled well, faded late" if cb.get("trav") else
                                           "poor, never travelled")

    # Harry: back from a break - how was it running at the END of last season, when fittest? Poor then is a worry,
    # unless it has a time-of-year pattern (good runs around this date in earlier years)
    if len(nh) >= 2 and (tday - date.fromisoformat(nh[-1]["date"])).days >= 60:
        end = nh[-3:]
        g = sum(_good(p) for p in end)
        endl = "ended well (2+ good of last 3)" if g >= 2 else "mixed (1 good)" if g == 1 else "ended poorly (0 good)"
        f["SEASON END form (back from a break)"] = endl
        doy = tday.timetuple().tm_yday
        near = [p for p in nh if date.fromisoformat(p["date"]).year < tday.year
                and min(abs(date.fromisoformat(p["date"]).timetuple().tm_yday - doy),
                        365 - abs(date.fromisoformat(p["date"]).timetuple().tm_yday - doy)) <= 45]
        toy = ("good at this time of year" if any(_good(p) for p in near) else
               "ran at this time of year, no good run" if near else "never ran at this time of year")
        f["SEASON END × time-of-year record"] = f"{endl.split(' (')[0]}, {toy}"

    # Harry (Macari): a jumper's runs on the Flat (or a Flat horse's over jumps) since its last run in today's
    # sphere - the model's form lines only look at the same sphere, the market sees it all
    other = [p for p in prev if (code(p["type"]) in "HCB") != (c in "HCB")]
    since = nh[-1]["date"] if nh else (tday - timedelta(days=365)).isoformat()
    recent_other = [p for p in other if p["date"] > since]
    if recent_other:
        good_o = sum(_good(p) for p in recent_other)
        f["OTHER CODE form since last run here"] = (
            ("Flat" if c in "HCB" else "jumps") + (" - good run(s)" if good_o else
                                                   f" - {'all poor' if len(recent_other) >= 2 else '1 poor run'}"))

    # conditions gate: going, trip, track type (own record)
    def record(pred):
        rs = [p for p in nh if pred(p)]
        if not rs:
            return "untried"
        return "suits" if any(_good(p) for p in rs) else ("fails" if len(rs) >= 2 else "1 poor run")

    f["going record"] = record(lambda p: _going(p["going"]) == g_now)
    if t["dist"]:
        f["trip record"] = record(lambda p: p["dist"] and abs(p["dist"] - t["dist"]) <= 2.5)
        # Harry: a big drop (or rise) in trip with no form at today's trip IN THIS CODE is a guess
        # (a bumper placing at 2m2f says little about a 2m4f chase)
        if nh and nh[-1]["dist"]:
            mv = t["dist"] - nh[-1]["dist"]
            move = ("drop 4f+" if mv <= -4 else "drop 2-4f" if mv <= -2 else "up 4f+" if mv >= 4
                    else "up 2-4f" if mv >= 2 else "same trip")
            at = [p for p in nh if code(p["type"]) == c and p["dist"] and abs(p["dist"] - t["dist"]) <= 2]
            ev = ("good run at trip" if any(_good(p) for p in at) else "ran at trip, no good run" if at
                  else "never run at trip")
            f["TRIP MOVE × evidence (same code)"] = f"{move}, {ev}"
    if grp != "?":
        f["track-type record"] = record(lambda p: track_group(p["course"], p["type"]) == grp)
    gate = [f.get("going record"), f.get("trip record"), f.get("track-type record")]
    fails = sum(x == "fails" for x in gate)
    if fails:
        f["DRILL conditions fails: how many"] = f"{fails} of 3"
    if f["going record"] == "fails":
        f["DRILL going fails × race"] = ("handicap" if t["hcap"] else "non-handicap") + " " + {"C": "chase", "H": "hurdle", "B": "bumper"}.get(c, c)
        f["DRILL going fails × ground"] = g_now
        tried = [p for p in nh if _going(p["going"]) == g_now]
        age = (tday - date.fromisoformat(tried[-1]["date"])).days
        f["DRILL going fails × last try"] = "≤1 year ago" if age <= 365 else ">1 year ago"
        f["DRILL going fails × form elsewhere"] = "good run elsewhere last 3" if any(_good(p) for p in nh[-3:]) else "no good run last 3"
    f["conditions gate"] = "fail" if "fails" in gate else ("all suit" if gate.count("suits") == 3 else "pass")

    # excused poor form: last 2 poor, but at the other track types, and has form at today's type
    if len(nh) >= 2 and grp != "?":
        l2 = nh[-2:]
        if all(_poor(p) for p in l2):
            away = all(track_group(p["course"], p["type"]) != grp for p in l2)
            f["poor last 2"] = "excused (other tracks)" if away and f.get("track-type record") == "suits" else "not excused"

    # core angle: excused poor form / unsuitable conditions + mark at/below last win + conditions suit
    if f.get("mark vs last win") in ("7+ below", "1-6 below", "-0/+3") and f["conditions gate"] != "fail":
        poor_recent = len(nh) >= 2 and sum(_poor(p) for p in nh[-3:]) >= 2
        f["CORE: on win mark, poor lately, conditions ok"] = "yes" if poor_recent else "no (in form)"

    # CORE variants (Harry's angle, piece by piece) - handicaps with a previous win in this code only
    lw = [p for p in same if p["pos"] == 1 and p["rating"]]
    if t["hcap"] and t["rating"] and lw and len(nh) >= 2:
        win = lw[-1]
        diff = t["rating"] - win["rating"]
        mark = ("≤0 (at/below)" if diff <= 0 else "+1-3") if diff <= 3 else None
        if mark:
            r3 = nh[-3:]
            poor_last = _poor(nh[-1])
            poor2 = all(_poor(p) for p in nh[-2:])
            poor23 = sum(_poor(p) for p in r3) >= 2
            poor_level = "last 2 poor" if poor2 else "2 of 3 poor" if poor23 else "last run poor" if poor_last else None
            if poor_level:
                f["CORE v: mark × poor"] = f"{mark}, {poor_level}"

                def unsuit(p):
                    return (_going(p["going"]) != _going(win["going"])
                            or (p["dist"] and win["dist"] and abs(p["dist"] - win["dist"]) > 2.5)
                            or track_group(p["course"], p["type"]) != track_group(win["course"], win["type"]))
                poor_runs = [p for p in r3 if _poor(p)]
                f["CORE v: poor runs in unsuitable conds"] = (
                    "all poor runs unsuitable" if all(unsuit(p) for p in poor_runs) else
                    "some" if any(unsuit(p) for p in poor_runs) else "none (poor in suitable conds)")
                m_g = _going(win["going"]) == g_now
                m_d = bool(t["dist"] and win["dist"] and abs(t["dist"] - win["dist"]) <= 2.5)
                m_t = track_group(win["course"], win["type"]) == grp
                f["CORE v: today matches last win"] = {3: "all 3", 2: "2 of 3", 1: "1 of 3", 0: "none"}[m_g + m_d + m_t]
                f["CORE v: × code"] = {"C": "chase", "H": "hurdle"}.get(c, c)
                f["CORE v: × class"] = _class_band(t["cls"])
                months = (tday - date.fromisoformat(win["date"])).days / 30.4
                f["CORE v: win age"] = "≤12m" if months <= 12 else "12-24m" if months <= 24 else "24m+"

    # riding-tactics plot: last win from the front, recently held up
    wins = [p for p in nh if p["pos"] == 1]
    if wins and len(nh) >= 2 and wins[-1]["style"] in ("F", "P"):
        recent = [p["style"] for p in nh[-2:]]
        if all(s in ("M", "H") for s in recent):
            f["won prominent, held up last 2"] = "yes"

    # travelled then faded last time
    # Harry: only an upgrade when that run was the first back from a break (needed the run)
    if last and last["trav"] and not _good(last):
        gap = (date.fromisoformat(last["date"]) - date.fromisoformat(prev[-2]["date"])).days if len(prev) >= 2 else None
        f["travelled well, faded LTO"] = "first run back (60+ days off)" if gap is None or gap >= 60 else "no break"

    # top weight
    if t["hcap"] and t["wt"] and t["wmax"] and t["wt"] >= t["wmax"]:
        spread = t["wmax"] - (t["wmin"] or t["wmax"])
        if spread >= 7:
            soft = g_now == "soft/heavy"
            f["top weight"] = ("small field" if t["field"] < 8 else "big field") + (", soft" if soft else "")

    # jumping
    if c == "C":
        cr = [p for p in prev if code(p["type"]) == "C"]
        hr = [p for p in prev if code(p["type"]) == "H"]
        if not cr:
            f["chase debut, hurdle runs"] = _bucket(len(hr), [1, 6, 12], ["0-1", "2-6", "7-12", "13+"])
        if last and last["err"]:
            f["jumping errors LTO"] = "yes"

    # bumper horses going hurdling
    if c == "H" and not [p for p in prev if code(p["type"]) == "H"]:
        bumpers = [p for p in prev if code(p["type"]) == "B"]
        f["hurdle debut, bumper runs"] = _bucket(len(bumpers), [0, 2], ["0", "1-2", "3+"])
        if bumpers and bumpers[-1]["pos"] == 1:
            f["hurdle debut, won last bumper"] = "yes"
    flat = [p for p in prev if code(p["type"]) == "F"]
    if len(flat) >= 3 and c in "HC":
        f["ex-Flat (3+ Flat runs)"] = f"{'hurdles' if c == 'H' else 'chases'}, {grp}"

    # French import first handicap here
    if "(FR)" in (t["horse"] or "") and t["hcap"]:
        here = [p for p in prev if p["region"] in ("GB", "IRE") and p["hcap"]]
        if not here:
            f["French-bred, first GB/IRE handicap"] = "yes"

    # summer form
    if last:
        m = int(last["date"][5:7])
        if 5 <= m <= 9 and _going(last["going"]) in ("good", "firm/fast") and _good(last):
            f["good LTO run was summer/fast ground"] = "yes"

    # course form (places vs wins)
    at = [p for p in nh if p["course"] == t["course"]]
    if at:
        f["course record"] = "won here" if any(p["pos"] == 1 for p in at) else (
            "placed here" if any(_good(p) for p in at) else "ran here, no good run")

    # past winners (Harry: overrated): won this race last year / course-and-distance winner
    def _cd(p):
        return p["course"] == t["course"] and code(p["type"]) == c and p["dist"] and t["dist"] \
            and abs(p["dist"] - t["dist"]) <= 1.5
    if any(_cd(p) and p["pos"] == 1 and 300 <= (tday - date.fromisoformat(p["date"])).days <= 430 for p in nh):
        f["won this race last year"] = "yes"
    elif any(_cd(p) and p["pos"] == 1 for p in nh):
        f["C&D winner"] = "yes"

    # ---- batch 2 ----
    # honking yard: last 14 days vs its own last year
    n14, w14, g14 = _form(db, "trainer_day", t["trainer_id"], t["date"], 14)
    n365, w365, _g = _form(db, "trainer_day", t["trainer_id"], t["date"], 365)
    if n14 >= 6 and n365 >= 40:
        base = w365 / n365
        sr = w14 / n14
        f["yard form (14 days vs own year)"] = ("honking (2x+, 4+ wins)" if w14 >= 4 and sr >= 2 * base else
                                                "cold (0 wins, 10+ runs)" if w14 == 0 and n14 >= 10 else "normal")
        f["yard ran well 14d (top3/≤5L)"] = _bucket(g14 / n14, [0.25, 0.45], ["<25%", "25-45%", "45%+"])

    # Harry: the serial placer that rarely wins (place form flatters it) - 10+ runs in this sphere
    if len(nh) >= 10:
        wins_n = sum(1 for p in nh if p["pos"] == 1)
        places_n = sum(1 for p in nh if p["pos"] in (2, 3))
        wr = wins_n / len(nh)
        f["SERIAL PLACER win rate × places"] = (
            ("wins under 10%" if wr < 0.10 else "wins 10-20%" if wr < 0.20 else "wins 20%+")
            + (", places a lot (30%+)" if places_n / len(nh) >= 0.30 else ", rarely places"))

    # Harry: flopped when fancied last time (SP 4/1 or shorter, unplaced, beaten 10L+) - and is it up in class now?
    if last and last.get("sp") and last["sp"] <= 5.0:
        flop = (last["pos"] is None or last["pos"] > 3) and (last["nf"] or (last["ovr"] is not None and last["ovr"] >= 10))
        if flop:
            lc, tc = _cls(last.get("cls")), _cls(t.get("cls"))
            move = ("up in class" if (lc and tc and tc < lc) else "down in class" if (lc and tc and tc > lc)
                    else "same class")
            f["FANCIED FLOP LTO × class move"] = move
            # Harry (Jubilant): no excuse if it was already fit - a flop on its comeback is forgivable, a flop
            # with a run under its belt (and a good one before it) is a worry
            i_last = len(prev) - 1
            before = prev[i_last - 1] if i_last >= 1 else None
            first_back = (before is None or (date.fromisoformat(last["date"])
                                             - date.fromisoformat(before["date"])).days >= 60)
            fit = ("flop on its comeback run" if first_back else
                   "flop when fit, after a good run" if _good(before) else "flop when fit, after a poor run")
            f["FANCIED FLOP LTO × fitness"] = fit

    # Harry: the yard's pecking order - a 3rd-string (weak) jockey is a red flag, but an outside booking of a
    # strong jockey who rarely rides for the yard is not the same thing
    if t.get("trainer_id") and t.get("jockey_id"):
        start = date.fromordinal(tday.toordinal() - 365).isoformat()
        try:
            rides = db.execute("SELECT jid, SUM(n) FROM tj_day WHERE tid=? AND date>=? AND date<? GROUP BY jid"
                               " ORDER BY 2 DESC", (t["trainer_id"], start, t["date"])).fetchall()
        except Exception:  # noqa: BLE001 - index built before tj_day existed
            rides = []
        total = sum(n for _j, n in rides)
        if total >= 20:
            rank = next((k for k, (j, _n) in enumerate(rides, 1) if j == t["jockey_id"]), None)
            mine = next((n for j, n in rides if j == t["jockey_id"]), 0)
            jn, jw, _jg = _form(db, "jockey_day", t["jockey_id"], t["date"], 365)
            sr = jw / jn if jn >= 20 else None
            q = "strong" if sr is not None and sr >= 0.12 else "weak" if sr is not None and sr < 0.08 else (
                "average" if sr is not None else "few rides")
            if rank in (1, 2):
                f["STABLE JOCKEY pecking order × jockey"] = f"yard's no.{rank}, {q}"
            elif mine >= 3:
                f["STABLE JOCKEY pecking order × jockey"] = f"yard's 3rd+ choice, {q}"
            else:
                f["STABLE JOCKEY pecking order × jockey"] = f"rarely rides for yard, {q}"
            # Harry: a lesser jockey is logistics when the yard is spread over several meetings or its no.1 is
            # riding elsewhere - but a red flag when the no.1 was free and not used. Day's plans are known the
            # night before (declarations): live passes them in t["day_plan"], the backtest reads the day's runs.
            if rank != 1 and rides:
                no1 = rides[0][0]
                plan = t.get("day_plan")
                if plan is not None:
                    meets = len(plan.get("trainer", {}).get(t["trainer_id"], set()))
                    no1_at = plan.get("jockey", {}).get(no1, set())
                else:
                    try:  # indexed lookup (plan_day); an index built before it existed just skips this factor
                        meets = db.execute("SELECT COUNT(*) FROM plan_day WHERE who='T' AND id=? AND date=?",
                                           (t["trainer_id"], t["date"])).fetchone()[0]
                        no1_at = {c for (c,) in db.execute("SELECT course FROM plan_day WHERE who='J' AND id=?"
                                                           " AND date=?", (no1, t["date"]))}
                    except Exception:  # noqa: BLE001
                        meets, no1_at = None, None
                if meets is not None:
                    elsewhere = bool(no1_at - {t["course"]})
                    who = "no.2" if rank == 2 else "3rd+/rare"
                    why = ("no.1 riding elsewhere" if elsewhere else "yard at 3+ meetings" if meets >= 3
                           else "no.1 available, not used")
                    f["STABLE JOCKEY lesser jockey × why"] = f"{who}: {why}"

    # Harry: a weak claimer on board (taking weight off but hasn't been winning) is a red flag
    if t.get("claim") and t.get("jockey_id"):
        n_all, w_all, _g = _form(db, "jockey_day", t["jockey_id"], t["date"], 3650)
        n12, w12, _g12 = _form(db, "jockey_day", t["jockey_id"], t["date"], 365)
        f["CLAIMER × jockey wins"] = (f"{int(t['claim'])}lb, " + (
            "no wins ever" if w_all == 0 else "no wins in 12m" if w12 == 0 else
            "1-4 wins in 12m" if w12 < 5 else "5+ wins in 12m"))
        if n_all >= 20:
            f["CLAIMER × jockey 12m strike rate"] = ("under 5%" if n12 and w12 / n12 < 0.05 else
                                                     "5-10%" if n12 and w12 / n12 < 0.10 else "10%+" if n12 else "no rides 12m")

    # jockey upgrade vs last run's jockey (12-month strike rates)
    if last and t["jockey_id"] and last.get("jockey_id") and t["jockey_id"] != last["jockey_id"]:
        a = _form(db, "jockey_day", t["jockey_id"], t["date"], 365)
        b = _form(db, "jockey_day", last["jockey_id"], t["date"], 365)
        if a[0] >= 30 and b[0] >= 30:
            d = a[1] / a[0] - b[1] / b[0]
            f["jockey change (12m SR)"] = "upgrade 5%+" if d >= 0.05 else "downgrade 5%+" if d <= -0.05 else "similar"
    elif last and t["jockey_id"]:
        f["jockey change (12m SR)"] = "same jockey"

    # headgear
    hg = set((t["headgear"] or "").lower()) - {" "}
    seen = set("".join((p.get("headgear") or "").lower() for p in prev))
    if hg - seen and prev:
        f["headgear"] = "first-time " + "".join(sorted(hg - seen))
    elif hg:
        runs_with = sum(1 for p in prev if set((p.get("headgear") or "").lower()) & hg)
        f["headgear"] = "2nd-4th time" if runs_with <= 3 else "regular"

    # class change
    if last and _cls(t["cls"]) and _cls(last["cls"]):
        d = _cls(t["cls"]) - _cls(last["cls"])
        f["class vs last run"] = "drop" if d > 0 else "rise" if d < 0 else "same"

    # this horse fresh: its record after 60+ days off
    if last and (tday - date.fromisoformat(last["date"])).days >= 60:
        fresh = [p for i, p in enumerate(prev[1:], 1)
                 if (date.fromisoformat(p["date"]) - date.fromisoformat(prev[i - 1]["date"])).days >= 60]
        f["after a break: own fresh record"] = ("goes well fresh" if any(_good(p) for p in fresh) else
                                                "poor fresh (2+)" if len(fresh) >= 2 else "unknown")

    # big weight: has it run well carrying this much?
    if t["hcap"] and t["wt"] and t["wt"] >= 158:
        heavy = [p for p in nh if p["wt"] and p["wt"] >= t["wt"] - 2]
        f["big weight (11st4+): own record"] = ("ran well with it" if any(_good(p) for p in heavy) else
                                                "poor with it (2+)" if len(heavy) >= 2 else "never carried it")

    # race type and trip (whole market, and the core angle by type)
    rt = t.get("rtype")
    trip = None
    if t["dist"]:
        trip = "2m-2m3" if t["dist"] < 19.5 else "2m4-2m7" if t["dist"] < 23.5 else "3m+"
    if rt and c in "HC":
        f["race type (all runners)"] = f"{rt} {'chase' if c == 'C' else 'hurdle'}"
    # Harry: form only really counts at a similar track type AND trip
    if grp != "?" and t["dist"] and nh:
        rel = [p for p in nh[-6:] if p["dist"] and abs(p["dist"] - t["dist"]) <= 2.5
               and track_group(p["course"], p["type"]) == grp]
        good_rel = any(_good(p) for p in rel)
        f["form at same track type + trip (last 6)"] = ("ran well there" if good_rel else
                                                         "poor there (2+)" if len(rel) >= 2 else
                                                         "1 poor run there" if rel else "not tried")
        recent_poor = sum(_poor(p) for p in nh[-2:]) >= 1 and not any(_good(p) for p in nh[-2:])
        recent_good = any(_good(p) for p in nh[-2:])
        if recent_poor and good_rel:
            f["recent × relevant form"] = "poor lately, good at this track+trip"
        elif recent_good and rel and not good_rel:
            f["recent × relevant form"] = "good lately, poor at this track+trip"
        elif recent_good and good_rel:
            f["recent × relevant form"] = "good lately and here"

    # Harry: in novices' handicaps marks are less reliable - lean on hot form instead
    if rt in ("novices' handicap", "open handicap") and f.get("LTO race hot × close"):
        f["hot form × handicap type"] = f"{rt}: {f['LTO race hot × close']}"
    if f.get("CORE: on win mark, poor lately, conditions ok") == "yes":
        if rt:
            f["CORE × race type"] = rt
        if trip:
            f["CORE × code × trip"] = f"{'chase' if c == 'C' else 'hurdle'} {trip}"

    # core angle drill-down (only horses that fit the main core angle)
    if f.get("CORE: on win mark, poor lately, conditions ok") == "yes":
        poor = [p for p in nh[-3:] if _poor(p)]
        rated = [p["rating"] for p in poor if p["rating"]]
        if rated and t["rating"]:
            drop = max(rated) - t["rating"]
            f["CORE × mark dropped since poor runs"] = ("dropped 5lb+" if drop >= 5 else "dropped 1-4lb" if drop >= 1
                                                       else "not dropped")
        worst = [p for p in poor]
        if worst:
            pu = any(p["nf"] for p in worst)
            far = max((p["ovr"] or 0) for p in worst)
            f["CORE × how poor"] = "PU/fell/UR" if pu else "beaten 30L+" if far >= 30 else "beaten 10-30L"
        if last:
            d = (tday - date.fromisoformat(last["date"])).days
            f["CORE × days since run"] = "≤21" if d <= 21 else "22-60" if d <= 60 else "61+"
        f["CORE × field size"] = "≤8" if t["field"] <= 8 else "9-13" if t["field"] <= 13 else "14+"
        if t.get("bsp"):
            b = t["bsp"]
            f["CORE × price"] = "BSP <5" if b < 5 else "BSP 5-10" if b < 10 else "BSP 10-20" if b < 20 else "BSP 20+"
        if last and t.get("jockey_id"):
            f["CORE × jockey vs last run"] = "same jockey" if t["jockey_id"] == last.get("jockey_id") else "new jockey"
            jc = f.get("jockey change (12m SR)")
            if jc:
                f["CORE × jockey change (12m SR)"] = jc
        if t.get("claim"):
            f["CORE × claimer taking weight off"] = f"{int(t['claim'])}lb claimer"

    # LTO winner raised in the weights (Harry: only if unexposed AND the form is hot;
    # no if it has already won a high-grade handicap)
    if t["hcap"] and last and last["pos"] == 1 and t["rating"] and last["rating"]:
        rise = t["rating"] - last["rating"]
        if rise >= 3:
            hc_runs = sum(1 for p in same if p["hcap"])
            won_big = any(p["pos"] == 1 and p["hcap"] and _cls(p["cls"]) and _cls(p["cls"]) <= 2 for p in prev)
            hot = f.get("won LTO × hot")
            prof = ("already won a Class 1-2 handicap" if won_big else
                    f"unexposed (≤4 hcaps), {hot or 'form unknown'}" if hc_runs <= 4 else
                    f"exposed (5+ hcaps), {hot or 'form unknown'}")
            f["won LTO, raised 3lb+ × profile"] = prof

    # claimer on a horse near its winning mark (Harry: can be a sign)
    if t.get("claim") and f.get("mark vs last win") in ("7+ below", "1-6 below", "-0/+3"):
        f["claimer × near winning mark"] = "yes"

    # stacked negatives (proven in both periods)
    neg = sum([f.get("won LTO × hot") == "cold", f.get("LTO race hot × close") == "cold, close",
               f.get("top weight") == "big field", f.get("won this race last year") == "yes",
               f.get("headgear") == "2nd-4th time", f.get("hurdle debut, bumper runs") == "3+"])
    if neg:
        f["NEGATIVES stacked"] = "2+" if neg >= 2 else "1"

    # class band (whole market efficiency by class) and the main core angle split by class
    band = _class_band(t["cls"])
    if band == "?" and t["region"] == "IRE":
        band = "Ireland"
    if band != "?":
        f["race class (all runners)"] = band
        if f.get("CORE: on win mark, poor lately, conditions ok") == "yes":
            f["CORE yes × class"] = band

    # racecard facts (bookie price, wind op, new yard, travel, prize)
    from .cardfx import lookup
    cx = lookup(db, t["race_id"], t["horse_id"]) if t.get("race_id") else None
    if cx:
        if cx["bookie"] and t.get("bsp"):
            r = t["bsp"] / cx["bookie"]
            f["BSP vs best bookie price"] = ("BSP 20%+ bigger" if r >= 1.2 else "BSP 5-20% bigger" if r >= 1.05 else
                                             "about the same" if r > 0.95 else "BSP 5%+ shorter")
        if cx["wind"]:
            f["wind op run"] = f"run {cx['wind_run'] or '1'} after"
        if cx["new_yard"] and prev and prev[-1].get("trainer_id") and prev[-1]["trainer_id"] != t.get("trainer_id"):
            f["first run for new yard"] = "yes"
        if cx["km"] is not None:
            far = "250km+" if cx["km"] >= 250 else "100-250km" if cx["km"] >= 100 else "<100km"
            f["travelled × yard runners at meeting"] = f"{far}, {'1-2' if cx['yard_runners'] <= 2 else '3+'} in race"
        if t["region"] == "GB" and last and last["region"] == "IRE" and cx["prize"]:
            f["Irish raider × prize"] = "£50k+" if cx["prize"] >= 50000 else "under £50k"

    # pace setup of today's race (from every runner's usual style before today). Live, the night before, the
    # race has no result yet, so the caller passes the field's styles in t["pace_styles"] (same rule as pstyle).
    styles = t.get("pace_styles")
    if styles is None:
        try:
            styles = dict(db.execute("SELECT horse_id, style FROM pstyle WHERE race_id=?", (t["race_id"],)).fetchall())
        except Exception:  # noqa: BLE001 - index built before pace setup existed
            styles = {}
    mine = styles.get(t["horse_id"])
    if mine and len(styles) >= 5:
        fronts = sum(1 for v in styles.values() if v == "F")
        setup = "lone front runner" if fronts == 1 and mine == "F" else (
            "pace duel/collapse (3+ F)" if fronts >= 3 else "normal")
        f["pace setup × my style"] = f"{setup}, me {mine}"

    # Harry (16 Dec): novice chasers - sent over fences QUICKLY (trainer sees a chaser), jumps pedigree even if the
    # hurdle form is modest
    if c == "C":
        chase_runs = [p for p in prev if code(p["type"]) == "C"]
        if len(chase_runs) <= 2:
            hrd = [p for p in prev if code(p["type"]) == "H"]
            quick = ("0-3 hurdle runs" if len(hrd) <= 3 else "4-7 hurdle runs" if len(hrd) <= 7 else "8+ hurdle runs")
            stage = "chase debut" if not chase_runs else "2nd/3rd chase"
            f["NOVICE CHASER quick switch"] = f"{quick} before fences, {stage}"
            hform = ("won over hurdles" if any(p["pos"] == 1 for p in hrd) else
                     "placed over hurdles" if any(_good(p) for p in hrd) else "modest hurdle form")
            f["NOVICE CHASER pedigree × hurdle form"] = f"{_sire_fences(db, t)}, {hform}"
            f["NOVICE CHASER quick × pedigree"] = f"{quick}, {_sire_fences(db, t)}"
            # Harry: a field full of Flat-bred horses with one proper chase-bred one - even if its form is poor
            sire = t.get("sire") or (db.execute("SELECT sire FROM horsesire WHERE horse_id=?", (t["horse_id"],))
                                     .fetchone() or [None])[0] if _has_table(db, "horsesire") else t.get("sire")
            me = sire_kind(db, sire)
            others = [k for k in _field_kinds(db, t) if k != "unknown"]
            jumpy = sum(k in ("jumps sire", "chase sire") for k in others)
            share = jumpy / len(others) if others else None
            fld = ("?" if share is None else "flat-bred field" if share <= 0.34 else
                   "jumps-bred field" if share >= 0.67 else "mixed field")
            f["PEDIGREE sire kind × field"] = f"{me}, {fld}"
            mine_c = me == "chase sire"
            n_chase = sum(k == "chase sire" for k in others)
            f["PEDIGREE only chase sire in field"] = ("yes" if mine_c and n_chase == 0 else
                                                     "one of several" if mine_c else "no")
            f["PEDIGREE sire kind × hurdle form"] = f"{me}, {hform}"

    # Harry (15 Dec): TRACK BIAS - does this track (on this going) favour front-runners or hold-up horses?
    # The model learns a weight per combination from the training years; sparse ones shrink to nothing.
    if mine:
        f["TRACK BIAS course × my style"] = f"{t.get('course')} {code(t.get('type') or '')}, me {mine}"
        f["TRACK BIAS course × going × my style"] = f"{t.get('course')} {code(t.get('type') or '')} {g_now}, me {mine}"
        f["TRACK BIAS shape × going × my style"] = f"{grp} {g_now}, me {mine}"

    # Flat: the draw (third of the field), by course, and with the horse's usual running style
    dr, fld = t.get("draw"), t.get("field") or 0
    if code(t.get("type") or "") == "F" and dr and fld >= 6:
        third = "low" if dr <= fld / 3 else "high" if dr > 2 * fld / 3 else "middle"
        f["draw third"] = third
        f["draw × course"] = f"{t.get('course')} {third}"
        if mine:
            f["draw × my style"] = f"{third}, me {mine}"

    # Irish raider
    if t["region"] == "GB" and last and last["region"] == "IRE":
        f["Irish raider"] = "yes"

    # what it takes to win at THIS course (Harry's track read), top grades only: in Class 1-3 the market
    # under-rates it a little (score 5-6 vs same price 1.02, 0-2 just 0.95; stays further at a stiff Class 3 1.06)
    m_cls = re.search(r"(\d)", str(t.get("cls") or ""))
    if m_cls and int(m_cls.group(1)) <= 3 and prev:
        f.update(_track_fit(t, prev, grp))
    return f


def _track_fit(t: dict, prev: list[dict], grp: str) -> dict:
    from .trackfit import _key, _side, hand
    dist = t.get("dist")
    if not dist or grp == "?":
        return {}
    pl = [p for p in prev if not p["nf"] and p["pos"] is not None and p["pos"] <= 3]
    ck, hd, sd = _key(t["course"]), hand(t["course"]), _side(t["going"])
    box = {"course": any(_key(p["course"]) == ck for p in pl)}
    if grp == "stiff":
        box["trip"] = any(p.get("dist") and p["dist"] >= dist + 2 for p in pl)
    elif grp == "sharp":
        box["trip"] = any(p.get("dist") and p["dist"] <= dist for p in pl)
    else:
        box["trip"] = any(p.get("dist") and abs(p["dist"] - dist) <= 2 for p in pl)
    box["similar"] = any(track_group(p["course"], p["type"]) == grp for p in pl)
    box["direction"] = any(hand(p["course"]) == hd for p in pl)
    box["jumping"] = code(t["type"]) == "F" or not any(p.get("err") or p["nf"] for p in prev[-4:])
    box["going"] = any(_side(p["going"]) == sd for p in pl)
    score = sum(box.values())
    out = {"TOP-GRADE track fit": "0-2" if score <= 2 else "3-4" if score <= 4 else "5-6"}
    if grp == "stiff":
        out["TOP-GRADE stays further, stiff track"] = "yes" if box["trip"] else "no"
    return out


RUN_SQL = """SELECT r.race_id, r.horse_id, r.horse, r.pos, r.nf, r.ovr, r.rating, r.rpr, r.bsp, r.wt, r.age, r.style,
       r.err, r.trav, r.trainer_id, r.jockey_id, r.headgear, r.claim, r.sp, r.draw, ra.cls, ra.date, ra.course, ra.type, ra.hcap, ra.going, ra.dist, ra.region, ra.field, ra.wmax, ra.wmin,
       ra.in_hist, x.brank, ra.rtype,
       (SELECT w.easy FROM runs w WHERE w.race_id = r.race_id AND w.pos = 1 LIMIT 1) AS easy_winner
FROM runs r JOIN races2 ra USING(race_id) LEFT JOIN rx x ON x.race_id = r.race_id AND x.horse_id = r.horse_id
WHERE r.horse_id IS NOT NULL ORDER BY r.horse_id, ra.date, ra.off"""
COLS = ["race_id", "horse_id", "horse", "pos", "nf", "ovr", "rating", "rpr", "bsp", "wt", "age", "style", "err",
        "trav", "trainer_id", "jockey_id", "headgear", "claim", "sp", "draw", "cls", "date", "course", "type", "hcap", "going", "dist", "region", "field", "wmax", "wmin", "in_hist",
        "brank", "rtype", "easy_winner"]


def run_sql(db, sql: str = RUN_SQL) -> str:
    """RUN_SQL, or with draw = NULL if the index was built before the draw was stored (until the next rebuild)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
    return sql if "draw" in cols else sql.replace("r.draw,", "NULL AS draw,")


ERA_COVER = {"real": 0, "fair": 0}


def _bfnorm(s: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)|^\d+\.\s*", "", (s or "").lower()))


def _clean_course(c: str) -> str:
    from .courses import _clean
    return _clean(c)


def _real_bsp(db, era: tuple) -> dict:
    """(day, course, horse) -> Betfair BSP from the historic files, for the old seasons."""
    try:
        rows = db.execute("SELECT day, venue, name, bsp FROM bfhist WHERE bsp > 1 AND day BETWEEN ? AND ?", era)
        # Betfair writes e.g. "NaN"/"Infinity" for BSP sometimes - keep real numbers only
        return {(d, _bfnorm(v), _bfnorm(n)): float(b) for d, v, n, b in rows
                if isinstance(b, (int, float)) and math.isfinite(b) and b > 1}
    except Exception:  # noqa: BLE001 - no Betfair history downloaded
        return {}


def target_rows(hist, regions=("GB", "IRE"), older: str | None = None, since: str | None = None,
                codes: str = "HCB", with_row: bool = False, era: tuple | None = None,
                bsp_from: str | None = None):
    """Yield (factors, bsp, won, date) for every NH run in the history window, horse by horse.
    era + bsp_from: old seasons at fair SP AND runs from bsp_from on at real BSP, in one pass (miner)."""
    db = hist.db
    read = hist.db.cursor()
    prev: list[dict] = []
    over = {}
    real: dict = {}
    if era:  # old seasons: no BSP, so use SP with the bookies' margin removed race by race ("fair SP")
        over = dict(db.execute("SELECT r.race_id, SUM(1.0/r.sp) FROM runs r JOIN races2 ra USING(race_id)"
                               " WHERE r.sp > 1 AND ra.date BETWEEN ? AND ? GROUP BY r.race_id", era))
        real = _real_bsp(db, era)  # ...unless the Betfair historic files gave us the real BSP
    ERA_COVER.update(real=0, fair=0)
    cur_h = None
    for row in read.execute(run_sql(db)):
        r = dict(zip(COLS, row))
        if r["horse_id"] != cur_h:
            cur_h, prev = r["horse_id"], []
        # performance vs expectation for this run (used by LATER runs only)
        fld = r["field"] or 0
        if r["brank"] and fld >= 4 and r["bsp"]:
            fin = r["pos"] if r["pos"] else fld
            r["pve"] = (r["brank"] - fin) / fld
        if era and bsp_from and r["date"] >= bsp_from:
            want = bool(r["bsp"])
        elif era:
            want = era[0] <= r["date"] <= era[1] and bool(r["sp"]) and r["race_id"] in over
            if want:
                b = real.get((r["date"], _bfnorm(_clean_course(r["course"] or "")), _bfnorm(r["horse"] or "")))
                if b and b > 1:
                    r = dict(r, bsp=b)
                    ERA_COVER["real"] += 1
                else:
                    r = dict(r, bsp=r["sp"] * over[r["race_id"]])  # fair price: probabilities sum to 1
                    ERA_COVER["fair"] += 1
        elif since:
            want = r["in_hist"] or r["date"] >= since
        else:
            want = (not r["in_hist"] and r["date"] >= older) if older else r["in_hist"]
        if want and r["bsp"] and r["region"] in regions and code(r["type"]) in codes:
            out = (factors_for(db, r, prev), r["bsp"], r["pos"] == 1, r["date"], code(r["type"]), r["race_id"])
            yield (*out, r) if with_row else out
        prev.append(r)


def _lay_roi(rows, commission: float = 0.02, cap: float = 50.0) -> float:
    """Laying £1 (backer's stake) at BSP: lose (BSP-1) when it wins, win £1 less commission when it loses."""
    rs = [r for r in rows if r["bsp"] <= cap]
    if not rs:
        return 0.0
    pl = sum(-(r["bsp"] - 1) if r["won"] else (1 - commission) for r in rs)
    risk = sum(r["bsp"] - 1 for r in rs)
    return pl / risk if risk else 0.0


def _acc_add(a: list, bsp: float, won: bool, commission: float = 0.02, cap: float = 50.0) -> None:
    """Running totals (no per-runner lists - the 2016-23 seasons don't fit in 1GB otherwise):
    n, wins, expected, variance, capped n, capped back P/L, lay P/L, lay risk."""
    p = 1 / bsp
    a[0] += 1
    a[1] += won
    a[2] += p
    a[3] += p * (1 - p)
    if bsp <= cap:
        a[4] += 1
        a[5] += (bsp - 1) * (1 - commission) if won else -1.0
        a[6] += -(bsp - 1) if won else (1 - commission)
        a[7] += bsp - 1


def _acc_stats(a: list) -> dict:
    n, w, e, var, cn, pl, lpl, lrisk = a
    return {"n": int(n), "w": int(w), "ae": (w / e) if e else 0.0, "z": ((w - e) / var ** 0.5) if var else 0.0,
            "roi": (pl / cn) if cn else 0.0, "lay": (lpl / lrisk) if lrisk else 0.0}


def factor_test(hist, min_n: int = 150, older: str | None = None, codes: str = "HCB",
                only_class: str | None = None, era: tuple | None = None) -> str:
    """older='2023-07-01': test on the seasons BEFORE the last 12 months instead (an independent check).
    Those races only include horses still racing last year (survivors), so every A/E there is shown
    RELATIVE to the baseline A/E of all runners in that period.
    Totals are kept per (factor, month) so memory stays small; the two halves split at the median month."""
    groups: dict[tuple, dict[str, list]] = defaultdict(dict)
    months: dict[str, int] = defaultdict(int)
    base_acc = [0.0] * 8
    # price-band adjustment: per factor, expected wins split by price band, plus the same for ALL runners,
    # so a factor is compared with other horses at the same price (removes favourite-longshot bias)
    bands = (3.0, 5.0, 10.0, 20.0, 50.0)
    band_all = [[0.0, 0.0] for _ in range(len(bands) + 1)]   # [wins, expected]
    band_grp: dict[tuple, list] = defaultdict(lambda: [0.0] * (len(bands) + 1))

    def band_of(price):
        for i, b in enumerate(bands):
            if price < b:
                return i
        return len(bands)
    first_day, last_day = "9999", "0000"
    for f, bsp, won, day, c, _rid, r in target_rows(hist, older=older, codes=codes, with_row=True, era=era):
        if only_class and (not r["hcap"] or _class_band(r["cls"]) != only_class):
            continue
        _acc_add(base_acc, bsp, won)
        bi = band_of(bsp)
        band_all[bi][0] += won
        band_all[bi][1] += 1 / bsp
        # year-by-year view of the two live angles
        if f.get("CORE: on win mark, poor lately, conditions ok") == "yes":
            f["YEAR core angle"] = day[:4]
            if f.get("CORE yes × class") in ("Class 4", "Ireland"):
                f["YEAR core ⭐ Class 4 / Ireland"] = day[:4]
        if r["hcap"] and _class_band(r["cls"]) == "Class 3" and f.get("LTO race hot × close") == "cold, beaten far":
            f["YEAR Class 3 angle"] = day[:4]
        if f.get("going record") == "fails":
            f["DRILL going fails × price"] = "BSP <5" if bsp < 5 else "BSP 5-15" if bsp < 15 else "BSP 15+"
        m = day[:7]
        months[m] += 1
        first_day, last_day = min(first_day, day), max(last_day, day)
        for k, v in f.items():
            if v is not None:
                a = groups[(k, v)].get(m)
                if a is None:
                    a = groups[(k, v)][m] = [0.0] * 8
                _acc_add(a, bsp, won)
                band_grp[(k, v)][bi] += 1 / bsp
    if not months:
        return "No targets - run factorindex first."
    total, run, mid = sum(months.values()), 0, None
    for m in sorted(months):
        run += months[m]
        if run >= total / 2:
            mid = m
            break
    base = _acc_stats(base_acc)["ae"] if older else 1.0
    out = [f"HARRY FACTORS vs BSP · {only_class + ' handicaps · ' if only_class else ''}"
           f"{'FLAT/AW' if codes == 'F' else 'NH'} runs {first_day} → {last_day} · split after {mid}",
           "A/E >1 = beats BSP. ✅ = both halves >1.05 and z>2 · ❌ = both halves <0.95 and z<-2"]
    if era:
        cov = ERA_COVER["real"] / max(1, ERA_COVER["real"] + ERA_COVER["fair"])
        out.append(f"OLD SEASONS {era[0][:4]}-{era[1][:4]} · {cov:.0%} at real Betfair BSP, the rest at FAIR SP "
                   "(SP with the margin removed)")
    if older:
        out.append(f"OLDER SEASONS CHECK · baseline A/E of all runners {base:.2f} (survivor bias) - "
                   "figures below are divided by it")
    out.append("")
    last_k = None

    def merged(by_month, keep):
        t = [0.0] * 8
        for mm, a in by_month.items():
            if keep(mm):
                t = [x + y for x, y in zip(t, a)]
        return t
    for (k, v), by_month in sorted(groups.items()):
        tot = merged(by_month, lambda mm: True)
        if tot[0] < min_n:
            continue
        s = _acc_stats(tot)
        a = _acc_stats(merged(by_month, lambda mm: mm <= mid))
        b = _acc_stats(merged(by_month, lambda mm: mm > mid))
        if older:
            for d in (s, a, b):
                d["ae"] /= base
        # A/E vs horses at the same price: expected = sum over bands of (expected × that band's overall A/E)
        e_adj = sum(e * (band_all[i][0] / band_all[i][1] if band_all[i][1] else 1.0)
                    for i, e in enumerate(band_grp[(k, v)]))
        adj = (tot[1] / e_adj) if e_adj else 0.0
        tag = ("✅" if a["ae"] > 1.05 and b["ae"] > 1.05 and s["z"] > 2 else
               "❌" if a["ae"] < 0.95 and b["ae"] < 0.95 and s["z"] < -2 else "  ")
        if k != last_k:
            out.append(f"\n{k}")
            last_k = k
        out.append(f"{tag} {str(v)[:22]:22} n{s['n']:<6} A/E {s['ae']:.2f} ({a['ae']:.2f}/{b['ae']:.2f})"
                   f" z{s['z']:+.1f} ROI {s['roi']:+.0%} · vs same price {adj:.2f}"
                   + (f" · LAY {s['lay']:+.0%}" if s["ae"] < 0.97 else ""))
    out.append("\nALL RUNNERS by price (shows the favourite-longshot bias of the benchmark):")
    names = ["<3.0", "3-5", "5-10", "10-20", "20-50", "50+"]
    for i, (w, e) in enumerate(band_all):
        if e:
            out.append(f"  {names[i]:6} A/E {w / e:.2f} (wins {int(w)}, expected {e:.0f})")
    return "\n".join(out)


def diag(hist) -> str:
    """Why some factors didn't appear: RPR values and comment phrases actually in the data."""
    db = hist.db
    out = []
    n, with_rpr = db.execute("SELECT COUNT(*), COUNT(rpr) FROM runs").fetchone()
    out.append(f"runs {n}, with numeric RPR {with_rpr}")
    for k in ("trav", "easy", "err", "stayed"):
        out.append(f"{k}: {db.execute(f'SELECT SUM({k}) FROM runs').fetchone()[0]}")
    hc, = db.execute("SELECT COUNT(*) FROM races2 WHERE hcap=1 AND in_hist=1").fetchone()
    out.append(f"handicaps in history window: {hc}")
    return "\n".join(out)


def model_test(hist, ridge: float = 20.0, min_n: int = 300) -> str:
    """Market + Harry factors -> own price. Fit on first half of the year, judge on the second half.

    p_model = softmax-free logistic on top of the market: logit(p) = a*logit(p_mkt) + sum(b_k * factor_k).
    The market price is BSP with the overround removed. Then: does backing where our price beats BSP make money?
    """
    import numpy as np

    rows = []
    over = dict(hist.db.execute("SELECT race_id, SUM(1.0/bsp) FROM runs WHERE bsp > 1 GROUP BY race_id"))
    for f, bsp, won, day, _c, rid in target_rows(hist):
        pm = (1 / bsp) / (over.get(rid) or 1)
        rows.append((f, bsp, won, day, min(max(pm, 1e-4), 0.98)))
    if not rows:
        return "No targets - run factorindex first."
    mid = sorted(r[3] for r in rows)[len(rows) // 2]
    train = [r for r in rows if r[3] < mid]
    test = [r for r in rows if r[3] >= mid]
    counts: dict = defaultdict(int)
    for f, *_ in train:
        for k, v in f.items():
            if v is not None and not k.startswith("DRILL"):
                counts[(k, v)] += 1
    feats = sorted(kv for kv, c in counts.items() if c >= min_n)
    idx = {kv: i + 2 for i, kv in enumerate(feats)}

    def matrix(rs):
        X = np.zeros((len(rs), len(feats) + 2))
        X[:, 0] = 1.0
        for i, (f, _b, _w, _d, pm) in enumerate(rs):
            X[i, 1] = math.log(pm / (1 - pm))
            for k, v in f.items():
                j = idx.get((k, v))
                if j:
                    X[i, j] = 1.0
        return X, np.array([float(r[2]) for r in rs])

    X, y = matrix(train)
    w = np.zeros(X.shape[1])
    w[1] = 1.0
    reg = np.full(X.shape[1], ridge)
    reg[:2] = 0.0
    for _ in range(25):  # Newton / IRLS with ridge on the factor weights
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (p - y) + reg * w
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(reg + 1e-9)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-6:
            break

    Xt, yt = matrix(test)
    pt = 1 / (1 + np.exp(-Xt @ w))
    pmk = np.array([r[4] for r in test])

    def ll(p):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return float(-(yt * np.log(p) + (1 - yt) * np.log(1 - p)).mean())

    out = [f"OWN PRICES: market + factors · fit {len(train)} runs (to {mid}) · tested on {len(test)} later runs",
           f"market slope {w[1]:.3f} (1 = market spot on) · {len(feats)} factors used",
           f"log-loss test: market {ll(pmk):.5f} vs ours {ll(pt):.5f} ({'BETTER' if ll(pt) < ll(pmk) else 'worse'})", "",
           "Biggest factor effects (× on the odds of winning):"]
    eff = sorted(((w[j], kv) for kv, j in idx.items()), key=lambda t: -abs(t[0]))[:14]
    for b, (k, v) in eff:
        out.append(f"  ×{math.exp(b):.2f}  {k}: {v}")
    out.append("")
    out.append("Backing where our price beats BSP (second half only, 2% commission, ROI ignores BSP>50):")
    for edge in (1.03, 1.05, 1.10, 1.20):
        sel = [{"bsp": r[1], "won": r[2]} for r, p in zip(test, pt) if p * r[1] * 0.98 > edge]
        if sel:
            s = stats(sel)
            out.append(f"  edge >{(edge - 1) * 100:.0f}%: n{s['n']} A/E {s['ae']:.2f} z{s['z']:+.1f} ROI {s['roi']:+.1%}")
    return "\n".join(out)
