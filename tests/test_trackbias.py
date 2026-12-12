import itertools
import random
import sqlite3
import string
from types import SimpleNamespace

from bbbot import trackbias


def test_trackbias_report(tmp_path):
    rng = random.Random(8)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, going TEXT, region TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, ovr REAL,"
               " style TEXT)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10am REAL, a10am REAL, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    k = 0
    for year in range(2016, 2027):
        for dd in range(60):
            day = f"{year}-{1 + dd % 12:02d}-{1 + dd % 27:02d}"
            course = ["Ludlow", "Carlisle", "Kelso"][dd % 3]
            rid = f"r{k}"
            k += 1
            db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?)", (rid, day, course, "Hurdle",
                                                                   "Soft" if dd % 2 else "Good", "GB"))
            w = rng.randrange(8)
            if course == "Ludlow" and rng.random() < 0.6:
                w = rng.randrange(2)  # front-runners do better at Bangor
            for h in range(8):
                nm = f"{tags[h + 8 * (dd % 5)]} horse"
                st = "F" if h < 2 else "H"
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (rid, f"h{h}{dd % 5}", nm, 1 if h == w else 5,
                                                                       0, 0 if h == w else 20, st))
                db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?)", (day, course, nm, 8.0, 5, 8.0, int(h == w)))
    t = trackbias.run(SimpleNamespace(db=db), sheet_dir=str(tmp_path))
    assert "TRACK BIAS CHEAT SHEETS" in t and "STABLE?" in t and "+1 suits the bias" in t
    sheet = (tmp_path / "track_sheets.md").read_text()
    assert "## Ludlow" in sheet and "favours front" in sheet
