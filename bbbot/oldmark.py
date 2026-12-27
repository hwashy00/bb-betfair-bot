"""The 🔥 on Rule L's list (Harry 27 Dec: 'add it yeah'): GOOD OLD FORM, forgotten.py's rule exactly - passed 2025 and, once, the locked 2026 at spotting horses that
get backed (GB +8.2%, Ireland +5.7% more than others at the same price). Not a bet by itself, and it never decides one: only a mark, with a running score of its own.

Written down before the first marked bet, GB and Ireland together, prices as they'd be paid: after 100 marked bets, are they worth more against SP than the rest?
In the tests rule L's GB bets with it made +32% and +26%, without it +23% and +16%.

Days logged before the mark existed (26 December on) are marked from the results, using only what was known before each day."""
from __future__ import annotations

from datetime import date

from . import ownlive
from .factors import _num, code
from .forgotten import CLEAR, FIT, ability, careers
from .livetest import norm

FIRE, TARGET = "🔥", 100
TABLE = "CREATE TABLE IF NOT EXISTS ownold (tab TEXT, day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, old INTEGER, PRIMARY KEY (tab, day, race_id, horse_id))"


def has(db, t: str) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone())


def missing(db) -> dict:
    """{(tab, day, race): [(horse_id, horse)]} logged and not marked yet."""
    db.execute(TABLE)
    out: dict = {}
    for region in ("GB", "IRE"):
        tab = ownlive.TAB[region]
        if has(db, tab):
            for d, r, h, n in db.execute(f"SELECT day, race_id, horse_id, horse FROM {tab} t WHERE NOT EXISTS (SELECT 1 FROM ownold o WHERE o.tab=? AND o.day=t.day AND o.race_id=t.race_id)", (tab,)):
                out.setdefault((tab, d, r), []).append((h, n))
    return out


def mark(db, races) -> int:
    """Mark every logged race found in `races` (racecards or results: anything with race_id and runners' marks). Returns races marked."""
    todo = missing(db)
    if not todo:
        return 0
    ids = {k[2] for k in todo}
    marks = {}
    for rc in races:
        if rc.get("race_id") in ids:
            marks[rc["race_id"]] = {r.get("horse_id"): _num(r.get("ofr") or r.get("or")) for r in rc.get("runners") or []}
    todo = {k: v for k, v in todo.items() if k[2] in marks}
    if not todo:
        return 0
    days = [k[1] for k in todo]
    runs, field = careers(db, f"{int(min(days)[:4]) - 1}-01-01", max(days))
    last: dict = {}                                                     # each horse's hurdle and chase days: fitness doesn't count bumpers, as in the test
    for hid in {h for v in todo.values() for h, _n in v}:
        last[hid] = sorted(str(d)[:10] for d, t in db.execute("SELECT ra.date, ra.type FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=?", (hid,)) if code(str(t or "")) in ("H", "C"))
    rows = []
    for (tab, day, rid), hs in todo.items():
        for hid, horse in hs:
            a, unwon, low = ability(hid, day, marks[rid].get(hid), runs, field)
            prev = [d for d in last[hid] if d < day]
            fit = bool(prev) and (date.fromisoformat(day) - date.fromisoformat(prev[-1])).days <= FIT
            rows.append((tab, day, rid, hid, horse, int(a == a and a >= CLEAR and unwon and low and fit)))
    db.executemany("INSERT OR IGNORE INTO ownold VALUES (?,?,?,?,?,?)", rows)
    db.commit()
    return len(todo)


def marked(db) -> dict:
    """{(day, horse's name): True / False} for every marked runner."""
    return {(d, norm(h)): bool(o) for d, h, o in db.execute("SELECT day, horse, old FROM ownold")} if has(db, "ownold") else {}


def score(hist) -> str:
    """The marked bets against the rest, as they'd be paid."""
    m = marked(hist.db)
    rows = [r for r in ownlive.paid(hist) if (r["day"], r["key"]) in m]
    if not rows:
        return ""
    yes, no = ([r for r in rows if m[(r["day"], r["key"])] is w] for w in (True, False))
    return ownlive.paid_line(yes, f"{FIRE} GOOD OLD FORM ({len(yes)} of {TARGET})") + "\n" + ownlive.paid_line(no, "   the rest")
