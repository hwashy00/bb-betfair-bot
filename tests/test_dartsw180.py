from unittest import mock

from bbbot import dartsw180 as W
from tests.test_darts180 import _db


def test_edition_and_legs():
    assert W.edition("2024-12-20") == 2024 and W.edition("2025-01-02") == 2024
    lps = W.legs_per_set(0.6, 0.6)
    assert 4.0 < lps < 4.3 and W.legs_per_set(0.8, 0.45) < lps  # mismatches have shorter sets
    assert W.sets_legs(0.95, 3) < W.sets_legs(0.5, 3)


def test_run_finds_worlds_overprediction():
    db = _db(n=700)
    # last 300 matches become Worlds sets matches where 180s come in at ~70% of the players' normal rate
    ids = [r[0] for r in db.execute("SELECT match_id FROM st_match ORDER BY match_id DESC LIMIT 300")]
    for i in ids:
        sh, sa = db.execute("SELECT s180_h, s180_a FROM st_match WHERE match_id=?", (i,)).fetchone()
        db.execute("UPDATE st_match SET league='PDC World Darts Championship', score_h=3, score_a=1, legs=14, "
                   "s180_h=?, s180_a=? WHERE match_id=?", (int(sh * 1.4 * 0.7), int(sa * 1.4 * 0.7), i))
    out = W.run(db)
    assert "BY EDITION" in out and "Worlds matches with Betfair 180s markets" in out
    import sqlite3
    from bbbot import dartsbf
    e = sqlite3.connect(":memory:")
    dartsbf.ensure(e)
    assert "No 180s markets" in W.run(e)
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsw180", lambda c: called.append(c)):
        m.main(["dartsw180"])
    assert called
