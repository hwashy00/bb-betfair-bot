"""Harry 29 Dec: 'only class 4 handicaps and 5 ... I look at some of these bets for class 3 and they've got no hope'. `rules --lowclass` passed 2025 (Class 4-5
+27.8% v Class 1-3 +11.2%, like with like +17.9%) and then its one go at 2026, never split by class before (+19.5% v +8.0%, like with like +12.6% give or take 6.2%).

So in GB the evening message takes its ten from Class 4 and 5 handicaps only. Ireland has no classes and stays as it is. Every bet is still logged and scored,
Class 1-3 included, and rule L's own tally is unchanged. The class is worked out exactly as the test did (formlines.level): graded 1-3, Listed 4, Class 1 = 5 ...
Class 5 = 9.

Written down before the first night: once there are 100 GB bets in Class 1-3, are they worth less against SP than the Class 4-5 ones, as they'd be paid?"""
from __future__ import annotations

from . import ownlive
from .factors import grade_of
from .formlines import level

TABLE = "CREATE TABLE IF NOT EXISTS ownclass (day TEXT, race_id TEXT, cls INTEGER, PRIMARY KEY (day, race_id))"
LOW, TARGET = (8, 9), 100


def _has(db, t: str) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone())


def missing(db) -> set:
    """GB race ids logged with no class saved yet."""
    db.execute(TABLE)
    if not _has(db, ownlive.TAB["GB"]):
        return set()
    return {r for r, in db.execute(f"SELECT DISTINCT race_id FROM {ownlive.TAB['GB']} t WHERE NOT EXISTS (SELECT 1 FROM ownclass c WHERE c.day=t.day AND c.race_id=t.race_id)")}


def mark(db, races) -> int:
    """Save the class of every logged GB race found in `races` (racecards or results). A race whose class can't be read is left for next time."""
    todo = missing(db)
    if not todo:
        return 0
    days, n = dict(db.execute(f"SELECT race_id, day FROM {ownlive.TAB['GB']}")), 0
    for rc in races:
        rid = rc.get("race_id")
        if rid in todo:
            lv = level(rc.get("race_class") or rc.get("class"), grade_of(rc), "GB")
            if lv:
                db.execute("INSERT OR IGNORE INTO ownclass VALUES (?,?,?)", (days[rid], rid, lv))
                todo.discard(rid)
                n += 1
    db.commit()
    return n


def classes(db) -> dict:
    return {(d, r): c for d, r, c in db.execute("SELECT day, race_id, cls FROM ownclass")} if _has(db, "ownclass") else {}


def score(hist) -> str:
    """GB bets in Class 4-5 against Class 1-3, and Ireland, as they'd be paid."""
    from .livetest import norm
    db, cls = hist.db, classes(hist.db)
    if not cls:
        return ""
    where = {}
    for region in ("GB", "IRE"):
        if _has(db, ownlive.TAB[region]):
            for d, r, h in db.execute(f"SELECT day, race_id, horse FROM {ownlive.TAB[region]} WHERE bet=1"):
                where[(d, norm(h))] = "IRE" if region == "IRE" else cls.get((d, r))
    rows = [(where.get((r["day"], r["key"])), r) for r in ownlive.paid(hist)]
    low, high, ire = ([r for c, r in rows if ok(c)] for ok in (lambda c: c in LOW, lambda c: isinstance(c, int) and c not in LOW, lambda c: c == "IRE"))
    return "\n".join([ownlive.paid_line(low, "CLASS 4-5, GB"), ownlive.paid_line(high, f"   Class 1-3, GB ({len(high)} of {TARGET})"), ownlive.paid_line(ire, "   Ireland")])
