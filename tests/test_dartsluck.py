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
