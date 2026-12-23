"""Harry 21 Dec - the new racing model, step 1: the FACTOR TABLE.

One row for every jumps runner (hurdles + chases, GB/IRE, 2016 on), holding only what was known BEFORE the race:
races are processed in date order and every running count is updated after the race is written, so nothing can see
the future. Written to its own file (features.sqlite next to history.sqlite) so the main database stays small.

Factors (Harry's list, 21 Dec):
  context      track, shape (e.g. sharp-undulating), group (sharp/galloping/stiff), ground in 5 bands, code, handicap,
               class level, trip, field size
  form         last 3 finishing positions (99 = didn't finish), DNFs in last 3, won last time out, last run "ran well"
               (won or beaten 5L or less, upgraded if it carried top weight), last run poor at a track type it has
               never placed at (excused), last run was its first back after 60+ days, hot form of its last race
               (how the others in the first 3 did next time)
  fitness      days since last run, today fresh (60+ days), record when fresh (runs / places after 60+ days off)
  exposure     jumps runs, handicap runs, runs in today's code (hurdles / chases)
  similar      form at today's exact shape and broad group in the last 2 years (runs / wins / places / ran well),
               form at today's shape on today's ground (all time)
  conditions   form on today's ground band, at today's trip (half-mile bands), trip / ground / class change v last run
  horse        age, weight carried (lb), official rating and its change over the last 2 runs, sire's jumps win rate
  market       10am and 30-min Betfair prices, Betfair SP, result
Times are left for step 1b (only from ~2021 and slow to build).
"""
from __future__ import annotations

import logging
import sqlite3
import time
from collections import deque
from datetime import date as _date
from pathlib import Path

log = logging.getLogger(__name__)

GO5 = ("good to firm", "good", "good to soft", "soft", "heavy")


def going5(g) -> int:
    """0 good to firm (or firm) · 1 good · 2 good to soft / yielding · 3 soft · 4 heavy · -1 unknown."""
    m = str(g or "").lower().split(",")[0].strip()
    if not m:
        return -1
    if "heavy" in m:
        return 4 if m.startswith("heavy") or "soft to heavy" not in m else 3
    if m.startswith("soft") or m in ("yielding to soft",):
        return 3
    if "good to soft" in m or m.startswith("yielding") or "good to yielding" in m:
        return 2
    if "firm" in m:
        return 0
    if "good" in m:
        return 1
    if "standard" in m:
        return -1
    return -1


def trip_band(d) -> int:
    try:
        return int(round(float(d or 0) / 4.0))  # half-mile bands
    except (TypeError, ValueError):
        return -1


COLS = [
    ("race_id", "TEXT"), ("date", "TEXT"), ("off", "TEXT"), ("course", "TEXT"), ("shape", "TEXT"), ("grp", "TEXT"),
    ("going5", "INTEGER"), ("code", "TEXT"), ("hcap", "INTEGER"), ("cls", "INTEGER"), ("dist", "REAL"),
    ("field", "INTEGER"), ("horse_id", "TEXT"), ("horse", "TEXT"),
    ("pos1", "INTEGER"), ("pos2", "INTEGER"), ("pos3", "INTEGER"), ("dnf3", "INTEGER"), ("lto_won", "INTEGER"),
    ("last_ranwell", "INTEGER"), ("last_topweight", "INTEGER"), ("last_excused", "INTEGER"),
    ("last_firstback", "INTEGER"), ("hot_w", "INTEGER"), ("hot_n", "INTEGER"),
    ("days_off", "INTEGER"), ("fresh", "INTEGER"), ("fresh_runs", "INTEGER"), ("fresh_pl", "INTEGER"),
    ("n_jumps", "INTEGER"), ("n_hcap", "INTEGER"), ("n_code", "INTEGER"),
    ("shp_runs", "INTEGER"), ("shp_w", "INTEGER"), ("shp_pl", "INTEGER"), ("shp_rw", "INTEGER"),
    ("grp_runs", "INTEGER"), ("grp_w", "INTEGER"), ("grp_pl", "INTEGER"), ("grp_rw", "INTEGER"),
    ("shpgo_runs", "INTEGER"), ("shpgo_pl", "INTEGER"),
    ("go_runs", "INTEGER"), ("go_w", "INTEGER"), ("go_pl", "INTEGER"),
    ("trip_runs", "INTEGER"), ("trip_w", "INTEGER"), ("trip_pl", "INTEGER"),
    ("trip_chg", "REAL"), ("go_chg", "INTEGER"), ("cls_chg", "INTEGER"),
    ("age", "INTEGER"), ("wt", "REAL"), ("rating", "REAL"), ("rating_chg2", "REAL"), ("sire_sr", "REAL"),
    ("sire_runs", "INTEGER"),
    ("p10am", "REAL"), ("p30", "REAL"), ("bsp", "REAL"), ("won", "INTEGER"), ("pos", "INTEGER"),
]


class _H:
    """One horse's running record (bounded memory: counters + short deques)."""
    __slots__ = ("last", "recent", "n_jumps", "n_hcap", "n_code", "go", "trip", "shpgo", "grp_pl_ever",
                 "fresh_runs", "fresh_pl", "rating_hist")

    def __init__(self):
        self.last = deque(maxlen=3)   # (ord, pos|None, ranwell, topweight, excused, firstback, race_id, dist, go5, cls)
        self.recent = deque()         # (ord, shape, grp, win, place, ranwell) - last 730 days
        self.n_jumps = 0
        self.n_hcap = 0
        self.n_code = {"H": 0, "C": 0}
        self.go = {}                  # go5 -> [runs, wins, places]
        self.trip = {}                # band -> [runs, wins, places]
        self.shpgo = {}               # (shape, go5) -> [runs, places]
        self.grp_pl_ever = set()      # groups it has placed (top 3) at
        self.fresh_runs = 0
        self.fresh_pl = 0
        self.rating_hist = deque(maxlen=3)


def build(db, out_path: str, horse_names: dict, since: str = "2014-06-01", write_from: str = "2016-01-01",
          progress=print, extra=(), prices: bool = True) -> dict:
    """Stream every race (all codes for the sire table, jumps for the rest) in date order and write the factor rows
    for jumps runners from `write_from`. Returns a summary dict.
    extra: rows for races still to come (same columns as q below), later than everything stored. prices=False: no Betfair columns."""
    from . import steam
    from .bftest import _norm
    from .courses import _clean, detail, group
    from .factors import code
    from .formlines import level

    t0 = time.time()
    o = steam.load(db, horse_names) if prices else {"kind": [], "day": [], "name": []}
    kinds = o["kind"]
    pidx = {(int(o["day"][i]), o["name"][i]): i for i in range(len(kinds))
            if str(kinds[i]).startswith(("Hurdle", "Chase", "unknown"))}  # jumps only - the server has 1GB
    try:
        sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    except sqlite3.Error:
        sire = {}
    shp_cache: dict = {}

    def shape_of(crs):
        if crs not in shp_cache:
            try:
                shp_cache[crs] = (detail(crs, "Hurdle") or "", group(crs, "Hurdle") or "")
            except Exception:  # noqa: BLE001
                shp_cache[crs] = ("", "")
        return shp_cache[crs]

    Path(out_path).unlink(missing_ok=True)
    out = sqlite3.connect(out_path)
    out.execute("CREATE TABLE features (" + ", ".join(f"{c} {t}" for c, t in COLS) + ")")
    ins = "INSERT INTO features VALUES (" + ",".join("?" * len(COLS)) + ")"
    H: dict = {}
    sire_c: dict = {}        # sire -> [jumps runs, wins]
    nextres: dict = {}       # race_id -> [wins, runs] of its first 3 home, next time out
    pending: dict = {}       # horse_id -> race_id it was in the first 3 of (waiting for its next run)
    q = ("SELECT ra.race_id, ra.date, ra.off, ra.course, ra.type, ra.hcap, ra.going, ra.dist, ra.cls, ra.grade,"
         " ra.region, ra.wmax, ru.horse_id, ru.horse, ru.pos, ru.nf, ru.ovr, ru.wt, ru.age, ru.rating"
         " FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ? AND ru.horse_id IS NOT NULL"
         " ORDER BY ra.date, ra.off, ra.race_id")
    batch: list = []
    nrows = nraces = 0
    cur_rid, rows = None, []

    def flush_race(rows):
        nonlocal nrows, nraces
        if not rows:
            return
        r0 = rows[0]
        rid, d_, off, crs_raw, typ, hcap, going, dist, cls, grade, region, wmax = r0[:12]
        c = code(str(typ or ""))
        d10 = str(d_)[:10]
        od = _date.fromisoformat(d10).toordinal()
        jumps = c in ("H", "C")
        crs = _clean(str(crs_raw or ""))
        shp, grp = shape_of(crs) if jumps else ("", "")
        g5 = going5(going)
        lvl = level(cls, grade, str(region or "").upper())
        tb = trip_band(dist)
        field = len(rows)
        try:
            wmx = float(wmax) if wmax else max(float(x[17] or 0) for x in rows)
        except (TypeError, ValueError):
            wmx = 0.0
        if jumps and d10 >= write_from:
            nraces += 1
            day_i = int(d10.replace("-", ""))
            for x in rows:
                hid, horse = x[12], x[13]
                h = H.get(hid)
                last = list(h.last) if h else []
                l1 = last[-1] if last else None
                while h and h.recent and od - h.recent[0][0] > 730:
                    h.recent.popleft()
                rec = list(h.recent) if h else []
                sp_ = [e for e in rec if e[1] == shp and shp]
                gp_ = [e for e in rec if e[2] == grp and grp]
                pos_l = [(e[1] if e[1] is not None else 99) for e in reversed(last)] + [None, None, None]
                hw = nextres.get(l1[6], [0, 0]) if l1 else [0, 0]
                go_ = (h.go.get(g5) if h else None) or [0, 0, 0]
                tr_ = (h.trip.get(tb) if h else None) or [0, 0, 0]
                sg_ = (h.shpgo.get((shp, g5)) if h else None) or [0, 0]
                rh = list(h.rating_hist) if h else []
                try:
                    rt_now = float(x[19]) if x[19] else None
                except (TypeError, ValueError):
                    rt_now = None
                s_ = sire.get(hid)
                sc = sire_c.get(s_, [0, 0]) if s_ else [0, 0]
                nm = horse_names.get(hid) or _norm(horse or "")
                pi = pidx.get((day_i, nm))
                p10 = float(o["p10"][pi]) if pi is not None and o["p10"][pi] > 1 else None
                p30 = float(o["p30"][pi]) if pi is not None and o["p30"][pi] > 1 else None
                bsp = float(o["bsp"][pi]) if pi is not None and o["bsp"][pi] > 1 else None
                pos = x[14] if x[14] is not None and not x[15] else None
                batch.append((
                    rid, d10, str(off or ""), crs, shp, grp, g5, c, int(hcap or 0), lvl, float(dist or 0), field,
                    hid, horse,
                    pos_l[0], pos_l[1], pos_l[2], sum(1 for e in last if e[1] is None),
                    int(bool(l1 and l1[1] == 1)),
                    int(bool(l1 and l1[2])), int(bool(l1 and l1[3])), int(bool(l1 and l1[4])),
                    int(bool(l1 and l1[5])), hw[0], hw[1],
                    (od - l1[0]) if l1 else None, int(bool(l1 and od - l1[0] >= 60)),
                    h.fresh_runs if h else 0, h.fresh_pl if h else 0,
                    h.n_jumps if h else 0, h.n_hcap if h else 0, (h.n_code.get(c, 0) if h else 0),
                    len(sp_), sum(e[3] for e in sp_), sum(e[4] for e in sp_), sum(e[5] for e in sp_),
                    len(gp_), sum(e[3] for e in gp_), sum(e[4] for e in gp_), sum(e[5] for e in gp_),
                    sg_[0], sg_[1], go_[0], go_[1], go_[2], tr_[0], tr_[1], tr_[2],
                    (float(dist or 0) - l1[7]) if l1 and l1[7] else None,
                    (g5 - l1[8]) if l1 and g5 >= 0 and l1[8] >= 0 else None,
                    (lvl - l1[9]) if l1 and lvl and l1[9] else None,
                    x[18], float(x[17]) if x[17] else None, rt_now,
                    (rt_now - rh[-2]) if rt_now is not None and len(rh) >= 2 and rh[-2] is not None else None,
                    (sc[1] / sc[0]) if sc[0] >= 30 else None, sc[0],
                    p10, p30, bsp, (int(o["won"][pi]) if pi is not None else (1 if pos == 1 else 0)), pos,
                ))
                nrows += 1
            if len(batch) >= 20000:
                out.executemany(ins, batch)
                out.commit()
                batch.clear()
        # update everyone's record AFTER the race (no look-ahead)
        top3 = [x[12] for x in rows if x[14] is not None and not x[15] and x[14] <= 3]
        for x in rows:
            hid = x[12]
            pos = x[14] if x[14] is not None and not x[15] else None
            won = pos == 1
            pr = pending.pop(hid, None)  # its previous top-3 race now gets this next-time-out result
            if pr is not None:
                nr = nextres.setdefault(pr, [0, 0])
                nr[0] += int(won)
                nr[1] += 1
            if not jumps:
                continue
            h = H.get(hid)
            if h is None:
                h = H[hid] = _H()
            place = pos is not None and pos <= 3
            try:
                ovr = float(x[16]) if x[16] is not None else None
            except (TypeError, ValueError):
                ovr = None
            try:
                wt = float(x[17]) if x[17] else None
            except (TypeError, ValueError):
                wt = None
            topw = bool(wt and wmx and wt >= wmx)
            ranwell = won or (pos is not None and ovr is not None and ovr <= (7 if topw else 5))
            excused = (not place) and bool(grp) and grp not in h.grp_pl_ever
            prev = h.last[-1] if h.last else None
            firstback = bool(prev and od - prev[0] >= 60)
            if firstback:
                h.fresh_runs += 1
                h.fresh_pl += int(place)
            h.last.append((od, pos, ranwell, topw, excused, firstback, rid, float(dist or 0), g5, lvl))
            h.recent.append((od, shp, grp, int(won), int(place), int(bool(ranwell))))
            h.n_jumps += 1
            h.n_hcap += int(bool(hcap))
            h.n_code[c] = h.n_code.get(c, 0) + 1
            gg = h.go.setdefault(g5, [0, 0, 0])
            gg[0] += 1
            gg[1] += int(won)
            gg[2] += int(place)
            tt = h.trip.setdefault(tb, [0, 0, 0])
            tt[0] += 1
            tt[1] += int(won)
            tt[2] += int(place)
            sg = h.shpgo.setdefault((shp, g5), [0, 0])
            sg[0] += 1
            sg[1] += int(place)
            if place and grp:
                h.grp_pl_ever.add(grp)
            try:
                h.rating_hist.append(float(x[19]) if x[19] else None)
            except (TypeError, ValueError):
                h.rating_hist.append(None)
            s_ = sire.get(hid)
            if s_:
                sc = sire_c.setdefault(s_, [0, 0])
                sc[0] += 1
                sc[1] += int(won)
            if place:
                pending[hid] = rid
        if jumps and top3:
            nextres.setdefault(rid, [0, 0])

    from itertools import chain
    for row in chain(db.execute(q, (since,)), extra):
        if row[0] != cur_rid:
            flush_race(rows)
            cur_rid, rows = row[0], []
            if nraces and nraces % 20000 == 0 and progress and nraces != getattr(build, "_last", 0):
                build._last = nraces
                progress(f"  ... {nraces} races, {nrows} rows, {time.time() - t0:.0f}s")
        rows.append(row)
    flush_race(rows)
    if batch:
        out.executemany(ins, batch)
    out.execute("CREATE INDEX IF NOT EXISTS ix_f_date ON features(date)")
    out.execute("CREATE INDEX IF NOT EXISTS ix_f_shape ON features(shape)")
    out.commit()
    out.close()
    return {"rows": nrows, "races": nraces, "secs": time.time() - t0, "path": out_path}


def summary(path: str) -> str:
    """Rows per year, how often each factor is filled in, and 3 sample rows - to eyeball before any model."""
    con = sqlite3.connect(path)
    n = con.execute("SELECT COUNT(*) FROM features").fetchone()[0]
    if not n:
        return "factor table is empty"
    out = [f"FACTOR TABLE - {n} jumps runners · {con.execute('SELECT COUNT(DISTINCT race_id) FROM features').fetchone()[0]}"
           f" races · {path}"]
    out.append("  per year: " + " | ".join(f"{y} {k}" for y, k in con.execute(
        "SELECT substr(date,1,4), COUNT(*) FROM features GROUP BY 1 ORDER BY 1")))
    out.append("  per shape: " + " | ".join(f"{s or '?'} {k}" for s, k in con.execute(
        "SELECT shape, COUNT(*) FROM features GROUP BY 1 ORDER BY 2 DESC")))
    fill = []
    for c, _t in COLS:
        k = con.execute(f"SELECT COUNT({c}) FROM features").fetchone()[0]
        fill.append(f"{c} {k / n:.0%}")
    out.append("  filled in: " + " · ".join(fill))
    cols = [c for c, _ in COLS]
    for row in con.execute("SELECT * FROM features WHERE p10am IS NOT NULL AND n_jumps >= 5 ORDER BY RANDOM() LIMIT 3"):
        out.append("\n  sample: " + " · ".join(f"{c}={v}" for c, v in zip(cols, row) if v not in (None, "")))
    con.close()
    return "\n".join(out)
