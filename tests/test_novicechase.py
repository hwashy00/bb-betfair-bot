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
    db.execute("CREATE TABLE hotlist (race_id TEXT, horse_id TEXT, ndate TEXT, good INT)")
    db.execute("INSERT INTO hotlist VALUES ('c1','A','2021-01-30',1), ('c1','B','2021-02-01',1), ('c1','C','2021-03-01',0), ('c1','D','2021-03-02',NULL)")
    return db


def test_flags():
    rows, _rec = novicechase.collect(_db())
    by = {r["date"]: r for r in rows}
    assert set(by) == {"2021-01-10", "2021-02-10"}
    assert "switched early (chase debut)" in by["2021-01-10"]["flags"]
    assert "track match" in by["2021-01-10"]["flags"]
    f2 = by["2021-02-10"]["flags"]
    assert "unlucky last time (2nd/3rd chase)" in f2 and "stepping up / bred to stay" in f2
    assert "hot AND close last time (2nd/3rd chase)" in f2  # A and B ran well before 10 Feb; C ran after
    assert by["2021-02-10"]["won"] and by["2021-02-10"]["stage"] == 2


def test_debut_runner_with_no_history():
    db = _db()
    db.execute("INSERT INTO races2 VALUES ('c3', '2021-03-01', '12:00', 'Ayr', 'Chase', 0, 'maiden', 24.0)")
    db.execute("INSERT INTO runs VALUES ('c3', 'NEW', 1, 0, 0, 0, 7.0, 8.0, 'T')")
    rows, _ = novicechase.collect(db)
    new = [r for r in rows if r["date"] == "2021-03-01"]
    assert len(new) == 1 and new[0]["stage"] == 1
