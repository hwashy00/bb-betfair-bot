import sqlite3

from bbbot import novicechase


def _db():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, off TEXT, course TEXT, type TEXT, hcap INT, rtype TEXT,"
               " dist REAL)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, pos INT, ovr REAL, nf INT, err INT, sp REAL, bsp REAL,"
               " trainer_id TEXT)")
    races = [("h1", "2020-10-01", "Hurdle", None, 20.0, "Ayr"), ("h2", "2020-11-01", "Hurdle", None, 20.0, "Ayr"),
             ("c1", "2021-01-10", "Chase", "beginners'", 20.0, "Ayr"), ("c2", "2021-02-10", "Chase", "novices'", 24.0, "Ayr")]
    for rid, d, t, rt, dist, crs in races:
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,0,?,?)", (rid, d, "12:00", crs, t, rt, dist))
    for rid, pos, ovr, err, sp in (("h1", 2, 1.0, 0, 4.0), ("h2", 1, 0, 0, 3.0), ("c1", 2, 3.0, 1, 5.0),
                                   ("c2", 1, 0, 0, 6.0)):
        db.execute("INSERT INTO runs VALUES (?,?,?,?,0,?,?,?,'T')", (rid, "X", pos, ovr, err, sp, sp * 1.1))
    return db


def test_flags():
    rows, _rec = novicechase.collect(_db())
    by = {r["date"]: r for r in rows}
    assert set(by) == {"2021-01-10", "2021-02-10"}
    assert "switched early (chase debut)" in by["2021-01-10"]["flags"]
    assert "track match" in by["2021-01-10"]["flags"]
    f2 = by["2021-02-10"]["flags"]
    assert "unlucky last time (2nd/3rd chase)" in f2 and "stepping up / bred to stay" in f2
    assert by["2021-02-10"]["won"] and by["2021-02-10"]["stage"] == 2
