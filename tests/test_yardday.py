import random
import sqlite3
from types import SimpleNamespace

from bbbot import yardday


def test_hhmm():
    assert yardday._hhmm("1:25") == "13:25" and yardday._hhmm("2026-01-01T14:05:00") == "14:05"
    assert yardday._hhmm("12:40") == "12:40"


def test_yardday_report():
    rng = random.Random(4)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, off TEXT, cls TEXT, region TEXT,"
               " hcap INTEGER)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, ovr REAL, trainer_id TEXT,"
               " jockey_id TEXT)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10 REAL, a10 REAL, bsp REAL, won INTEGER)")
    k = 0
    import itertools
    import string
    names = iter("".join(t) for t in itertools.product(string.ascii_lowercase, repeat=4))
    for year in (2016, 2017, 2020, 2021, 2024, 2025):
        for dd in range(1, 120):
            day = f"{year}-{1 + dd % 12:02d}-{1 + dd % 27:02d}"
            for race in range(4):
                rid = f"r{k}"
                k += 1
                db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?)",
                           (rid, day, f"C{dd}", "Hurdle", f"{1 + race}:30", "Class 4", "GB", race % 2))
                w = rng.randrange(6)
                for h in range(6):
                    nm = next(names)
                    tid = "topT" if h == 0 and race in (0, 2) else f"t{rng.randrange(50)}"
                    db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                               (rid, nm, 1 if h == w else 2 + h, 0, 0 if h == w else 20.0, tid, f"j{h}"))
                    db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?)",
                               (day, f"C{dd}", nm, 5.0, 1, 6.0, int(h == w)))
    t = yardday.run(SimpleNamespace(db=db))
    assert "LAY AT BSP" in t and "ROI on liability" in t
    assert "TOP YARDS & JOCKEYS" in t and "2 runners, FIRST beaten far" in t and "JOCKEYS" in t
