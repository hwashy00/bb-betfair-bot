import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsmkt


def _db():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    mk = []
    run = []
    for i in range(40):
        mid = f"1.{i}"
        test = i == 39
        mk.append((mid, str(i), "MATCH_ODDS", f"202{5 + i % 2}-11-0{1 + i % 9}", "", "x",
                   "A v B - test" if test else "A v B", "Match Odds", "GB", 0))
        # favourite (1.5 open -> 1.4 pre) wins 3 of 4; dog (3.0 -> 3.4)
        fw = int(i % 4 != 0)
        won_b = -1 if i == 38 else 1 - fw
        run += [(mid, 1, "A", 0, fw, 1.5, "", 1.5, 1.3, "", 5), (mid, 2, "B", 0, won_b, 3.0, "", 3.0, 3.4, "", 5)]
    db.executemany("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")", mk)
    db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")", run)
    return db


def test_rows_exclude_test_and_withdrawn():
    assert len(dartsmkt.rows(_db())) == 2 * 38


def test_stats_maths():
    s = dartsmkt.stats([(2.0, 1), (2.0, 0)])
    assert s["n"] == 2 and s["wins"] == 1 and abs(s["ae"] - 1.0) < 1e-9
    assert abs(s["roi"] - ((1 * 0.98) - 1) / 2) < 1e-9
    assert dartsmkt.stats([(60, 1)])["n"] == 0


def test_run_report():
    out = dartsmkt.run(_db())
    assert "SMALL SAMPLE" in out and "shortened 10%+ @open" in out and "drifted 10%+ @pre" in out
    assert "BY YEAR" in out and "2025 open" in out and "2026 pre favs <2.0" in out


def test_empty_db():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts markets yet" in dartsmkt.run(db)


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsmkt", lambda c: called.append(c)):
        m.main(["dartsmkt"])
    assert called


def test_draw_markets_and_bad_dates_excluded():
    db = _db()
    db.execute("INSERT INTO dbf_run VALUES ('1.5', 3, 'Draw', 0, 0, 9.0, '', 9.0, 9.0, '', 1)")
    db.execute("UPDATE dbf SET day='2099-01-01' WHERE market_id='1.6'")
    assert len(dartsmkt.rows(db)) == 2 * 36


def test_sharpness_table():
    out = dartsmkt.sharpness(_db())
    assert "IS THE OPENING PRICE GETTING SHARPER" in out
    lines = [ln for ln in out.splitlines() if ln.strip().startswith(("2025", "2026"))]
    assert len(lines) == 2
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts matches yet" in dartsmkt.sharpness(db)
