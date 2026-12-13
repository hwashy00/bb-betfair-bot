import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsmc, dartsover as O


def _bf(db, mid, day, a, b, wa, pa, pb, ip=None):
    db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
               (mid, mid, "MATCH_ODDS", day, f"{day}T13:00", f"{day}T13:10", f"{a} v {b}", "Match Odds", "GB", 0))
    db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                   [(mid, 1, a, 0, wa, pa, "", None, pa, "", 5), (mid, 2, b, 0, 1 - wa, pb, "", None, pb, "", 5)])
    for minute, ltp in (ip or []):
        db.execute("INSERT INTO dbf_ip VALUES (?, 1, ?, ?)", (mid, minute, ltp))


def _mc(db, day, tour, rnd, a, aa, b, ab, w):
    db.execute("INSERT OR REPLACE INTO mc_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (day, tour, rnd, "13:00", a.lower(), a, aa, 6 if w == 1 else 3, b.lower(), b, ab, 3 if w == 1 else 6, w))


def _db():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsmc.ensure(db)
    for i in range(10):  # Anna usually 90, beats Bob every time on TV
        _mc(db, f"2024-01-{1 + i:02d}", "Premier League 2024", f"R{i}", "Anna Smith", 90.0, "Bob Jones", 85.0, 1)
    for i in range(30):
        _mc(db, f"2024-02-{1 + i % 28:02d}", "World Series 2024", f"S{i}", "Anna Smith", 90.0, f"X{i} Y", 80.0, 1)
    _mc(db, "2024-03-01", "Players Championship 2024 PC 05", "Final", "Anna Smith", 104.0, "Carl Ray", 90.0, 1)
    _bf(db, "1.1", "2024-03-05", "Anna Smith", "Bob Jones", 1, 1.3, 3.8,
        ip=[(0, 1.3), (3, 2.6), (5, 2.8), (8, 3.2), (12, 1.05)])
    return db


def test_history_and_groups():
    h = O.mc_history(_db())
    last = h["anna smith"][-1]
    assert last["round"] == "final" and last["won"] and last["dev"] > 8
    assert sum(x["stage"] for x in h["anna smith"]) >= 30


def test_report():
    out = O.run(_db())
    assert "last game 8+ above his usual       n1" in out
    assert "won his last tournament            n1" in out
    assert "dominant in head-to-head (75%+)    n1" in out and "dominated in head-to-head (25%-)   n1" in out
    assert "5) IN-PLAY PANIC" in out and "drifted to 2.5+" in out


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsover", lambda c: called.append(c)):
        m.main(["dartsover"])
    assert called


def test_lag_and_duplicates():
    db = _db()
    _mc(db, "2024-03-04", "Players Championship 2024 PC 05", "Final", "Anna Smith", 104.0, "Carl Ray", 90.0, 1)
    assert "stored twice under different days: 1" in O.run(db)
    h = O.mc_history(db)["anna smith"]
    O.LAG = 2
    try:
        assert all(x["day"] < "2024-03-03" for x in O._before(h, "2024-03-05"))
    finally:
        O.LAG = 0
    assert any(x["day"] == "2024-03-04" for x in O._before(h, "2024-03-05"))


def test_cli_lag():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsover", lambda c: called.append(c)):
        m.main(["dartsover", "--lag=2"])
    assert called


def test_twin_guard_in_h2h_and_diagnostic():
    db = _db()
    # Anna v Bob on Betfair on 2024-03-05; add their own match on Mastercaller dated a day earlier
    _mc(db, "2024-03-04", "US Masters", "R1", "Anna Smith", 99.0, "Bob Jones", 85.0, 1)
    out = O.run(db)
    assert "dated EARLIER (the leak): 1 of 1" in out
