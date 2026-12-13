import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsluck as L


def _add(db, mid, day, a, b, wa, ip_a, ip_b, pa=2.0, pb=2.0):
    db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
               (mid, mid, "MATCH_ODDS", day, f"{day}T13:00", f"{day}T13:00", f"{a} v {b}", "Match Odds", "GB", 0))
    db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                   [(mid, 1, a, 0, wa, pa, "", None, pa, "", 5), (mid, 2, b, 0, 1 - wa, pb, "", None, pb, "", 5)])
    for sel, path in ((1, ip_a), (2, ip_b)):
        db.executemany("INSERT INTO dbf_ip VALUES (?, ?, ?, ?)", [(mid, sel, i, p) for i, p in enumerate(path)])


def test_group():
    assert L.group({"won": 0, "lo": 1.15, "hi": 3.0}) == "unlucky loser"
    assert L.group({"won": 0, "lo": 1.6, "hi": 3.0}) == "close loser"
    assert L.group({"won": 0, "lo": 2.4, "hi": 9.0}) == "beaten loser"
    assert L.group({"won": 1, "lo": 1.01, "hi": 4.0}) == "lucky winner"
    assert L.group({"won": 1, "lo": 1.01, "hi": 1.8}) == "comfy winner"
    assert L.group({"won": 1, "lo": None, "hi": None}) is None


def test_next_match_pairs_and_report():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    _add(db, "1.1", "2026-11-01", "Anna", "Bob", 0, [1.5, 1.12, 3.0, 50], [2.5, 8.0, 1.4, 1.01])  # Anna unlucky
    _add(db, "1.2", "2026-11-05", "Anna", "Carl", 1, [2.2, 1.5], [1.8, 3.0], pa=2.2, pb=1.7)       # Anna's next
    _add(db, "1.3", "2026-11-06", "Bob", "Dave", 0, [1.9, 4.0], [2.0, 1.2])                       # Bob was lucky
    _add(db, "1.4", "2027-01-30", "Carl", "Eve", 1, [1.5], [2.8])                                 # too long after
    pairs = L.next_matches(L.load(db))
    got = sorted((g, r["player"], r["market_id"]) for g, r in pairs)
    assert got == [("lucky winner", "bob", "1.3"), ("unlucky loser", "anna", "1.2")]
    out = L.run(db)
    assert "unlucky loser            n1      wins 1" in out and "BY YEAR" in out and "in-play low 1.10-1.20" in out


def test_empty():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts matches" in L.run(db)


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsluck", lambda c: called.append(c)):
        m.main(["dartsluck"])
    assert called


def _mc(db, day, tm, tour, n1, a1, n2, a2, w):
    from bbbot import dartsmc
    dartsmc.ensure(db)
    db.execute("INSERT INTO mc_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (day, tour, "R", tm, n1.lower(), n1, a1, 6 if w == 1 else 3, n2.lower(), n2, a2, 6 if w == 2 else 3, w))


def test_stat_group():
    assert L.stat_group(False, 4.0) == "lost, avg 3+ higher"
    assert L.stat_group(False, 1.0) == "lost, avg 0-3 higher"
    assert L.stat_group(False, -2.0) == "lost, avg lower"
    assert L.stat_group(True, -0.5) == "won, avg lower"
    assert L.stat_group(True, 5.0) == "won, avg 3+ higher"


def test_previous_mc_twin_and_same_day_rounds():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    _mc(db, "2026-11-01", "13:00", "PC 1", "Anna Smith", 99.0, "Bob Jones", 94.0, 2)   # Anna unlucky
    _mc(db, "2026-11-04", "12:00", "PC 2", "Anna Smith", 90.0, "Carl Ray", 95.0, 1)    # Anna lucky win, round 1
    _mc(db, "2026-11-04", "14:00", "PC 2", "Anna Smith", 92.0, "Dave Lee", 91.0, 2)    # round 2 (on Betfair)
    tl = L.mc_timelines(db)
    prev, twin = L.previous_mc(tl, "anna smith", "dave lee", "2026-11-04")
    assert twin and prev[3] == "carl ray" and prev[4] is True and prev[5] == -5.0
    prev, twin = L.previous_mc(tl, "anna smith", "zed", "2026-11-03")   # not on Mastercaller: last before the day
    assert not twin and prev[3] == "bob jones" and prev[4] is False and prev[5] == 5.0
    assert L.previous_mc(tl, "nobody", "x", "2026-11-03") == (None, False)


def test_run_stats():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    _mc(db, "2026-11-01", "13:00", "PC 1", "Anna Smith", 99.0, "Bob Jones", 94.0, 2)
    _mc(db, "2026-11-05", "13:00", "PC 2", "Anna Smith", 95.0, "Carl Ray", 93.0, 1)
    _add(db, "1.2", "2026-11-05", "Anna Smith", "Carl Ray", 1, [1.5], [3.0], pa=2.2, pb=1.7)
    out = L.run_stats(db)
    assert "found on Mastercaller: 1 of 1 (100%)" in out
    assert "lost, avg 3+ higher      n1      wins 1" in out and "BY YEAR" in out
    db2 = sqlite3.connect(":memory:")
    dartsbf.ensure(db2)
    assert "No Mastercaller matches" in L.run_stats(db2)


def test_links_report():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    _mc(db, "2026-11-05", "13:00", "PC 2", "Anna Smith", 95.0, "Carl Ray", 93.0, 1)
    _mc(db, "2026-11-06", "13:00", "PC 3", "Jonathan Wright", 95.0, "Carl Ray", 93.0, 1)
    _add(db, "1.2", "2026-11-05", "Anna Smith", "Carl Ray", 1, [1.5], [3.0])
    _add(db, "1.3", "2026-11-07", "Jon Wright", "Carl Ray", 1, [1.5], [3.0])
    out = L.links_report(db)
    row = next(ln for ln in out.splitlines() if ln.strip().startswith("2026"))
    assert row.split() == ["2026", "2", "100%", "100%"]  # Jon Wright -> Jonathan Wright, a day apart = same match
    assert "BY WEEKDAY" in out and "Thu 1(100%)" in out
