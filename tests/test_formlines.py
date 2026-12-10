import itertools
import random
import sqlite3
import string
from types import SimpleNamespace

from bbbot import formlines


def test_levels_and_going():
    assert formlines.level("Class 3", "", "GB") == 7 and formlines.level("", "Grade 1", "IRE") == 1
    assert formlines.level("", "", "IRE") is None and formlines.level("Class 1", "Grade 2", "GB") == 2
    assert formlines.going_side("Good To Soft") == "soft" and formlines.going_side("Standard") == "aw"


def test_collateral_form_report():
    rng = random.Random(7)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, hcap INTEGER, going TEXT,"
               " dist REAL, cls TEXT, region TEXT, grade TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10 REAL, a10 REAL, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    k = 0
    for g in range(400):
        base = ["2017", "2021", "2025"][g % 3]
        a, b, others = f"a{g}", f"b{g}", [f"o{g}_{i}" for i in range(4)]
        names = {a: f"{tags[g]} alpha", b: f"{tags[g]} bravo"}
        names.update({o: f"{tags[g]} other {chr(97 + i)}" for i, o in enumerate(others)})

        def race(day, cls, field, order, rid=None):
            nonlocal k
            rid = f"r{k}"
            k += 1
            db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (rid, day, "Kelso", "Chase", 0, "Soft", 20.0, cls, "GB", ""))
            for p, h in enumerate(order, 1):
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (rid, h, names[h], p, 0))
            return rid
        race(f"{base}-01-05", "Class 4", None, [a, b] + others[:2])          # A beats B
        race(f"{base}-02-05", "Class 2", None, [b] + others[2:])             # B wins at Class 2
        order = [a] + others if rng.random() < 0.35 else others[:2] + [a] + others[2:]
        day = f"{base}-03-05"
        race(day, "Class 2", None, order)                                    # A at Class 2
        for h in order:
            bsp = 4.0 if h == a else 6.0
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?)", (day, "Kelso", names[h], bsp, 1, bsp,
                                                                      int(h == order[0])))
    t = formlines.run(SimpleNamespace(db=db))
    assert "COLLATERAL FORM" in t and "1 line" in t and "Class 2" in t and "2024-26" in t
    assert "n400" in t.split("SIMILAR-CONDITIONS LINES:")[1].split("\n")[2]
