import itertools
import random
import sqlite3
import string
from types import SimpleNamespace

from bbbot import trackfit


def test_hand():
    assert trackfit.hand("Cheltenham") == "L" and trackfit.hand("Kempton") == "R"


def test_trackfit_report():
    rng = random.Random(5)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, going TEXT, dist REAL,"
               " hcap INTEGER, cls TEXT, region TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, err INTEGER)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10am REAL, a10am REAL, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    k = 0
    for year in (2017, 2021, 2025):
        for dd in range(150):
            day = f"{year}-{1 + dd % 12:02d}-{1 + dd % 27:02d}"
            course = ["Cheltenham", "Kempton", "Aintree"][dd % 3]
            rid = f"r{k}"
            k += 1
            db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?,?)", (rid, day, course, "Chase", "Soft", 20.0 + dd % 3 * 4,
                                                                         1, "Class 3", "GB"))
            w = rng.randrange(8)
            for h in range(8):
                nm = f"{tags[h + 8 * (dd % 6)]} horse"
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)", (rid, f"h{h}{dd % 6}", nm, 1 if h == w else 2 + h % 6,
                                                                     0, int(rng.random() < 0.1)))
                db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?)", (day, course, nm, 8.0, 5, 8.0, int(h == w)))
    t = trackfit.run(SimpleNamespace(db=db))
    assert "WHAT IT TAKES TO WIN HERE" in t and "CHELTENHAM ONLY" in t and "THE TRIP BOX BY TRACK TYPE" in t
