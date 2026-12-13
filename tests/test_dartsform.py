import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsform as F, dartsmc


def _bf(db, mid, day, a, b, wa, pa, pb):
    db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
               (mid, mid, "MATCH_ODDS", day, f"{day}T13:00", f"{day}T13:00", f"{a} v {b}", "Match Odds", "GB", 0))
    db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                   [(mid, 1, a, 0, wa, pa, "", None, pa, "", 5), (mid, 2, b, 0, 1 - wa, pb, "", None, pb, "", 5)])


def _mc(db, day, tour, a, aa, sa, b, ab, sb):
    db.execute("INSERT INTO mc_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (day, tour, "R", "13:00", a.lower(), a, aa, sa, b.lower(), b, ab, sb, 1 if sa > sb else 2))


def _db():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsmc.ensure(db)
    # Anna: 20 matches at 85, then 4 at 95 -> hot
    for i in range(20):
        _mc(db, f"2024-01-{1 + i:02d}", "PC", "Anna Smith", 85.0, 6, "Filler Guy", 80.0, 2)
    for i in range(4):
        _mc(db, f"2024-02-{1 + i:02d}", "PC", "Anna Smith", 95.0, 6, "Filler Guy", 80.0, 2)
    _mc(db, "2024-03-01", "Players Championship 2024 PC 05", "Anna Smith", 96.0, 6, "Bob Jones", 90.0, 4)
    _mc(db, "2024-03-02", "PDC World Championship 2024", "Anna Smith", 96.0, 3, "Carl Ray", 90.0, 1)
    _bf(db, "1.1", "2024-03-01", "Anna Smith", "Bob Jones", 1, 1.6, 2.4)
    _bf(db, "1.2", "2024-03-02", "Anna Smith", "Carl Ray", 1, 1.5, 2.8)
    return db


def test_format_and_trend():
    from bbbot.dartsavg import _mc_rows
    from bbbot.dartself import matches
    db = _db()
    ms = matches(db)
    idx = F._mc_scores(db)
    assert F.format_of(ms[0], idx) == "first to 6 (bo11)" and F.format_of(ms[1], idx) == "sets match"
    rows = F.attach_form(ms, _mc_rows(db))
    assert rows[0]["trend"][0] > 3 and rows[0]["trend"][1] is None  # Anna hot, Bob too few matches


def test_report():
    out = F.run(_db())
    assert "4) MATCH LENGTH" in out and "first to 6 (bo11)" in out and "sets match" in out
    assert "5) FORM TREND" in out and "hot: +3 or more" in out and "TREND GAP" in out
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts matches yet" in F.run(db)


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsform", lambda c: called.append(c)):
        m.main(["dartsform"])
    assert called
