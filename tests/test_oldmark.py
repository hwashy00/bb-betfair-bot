import json

import numpy as np

from bbbot import forgotten as fg, oldmark as om, ownlive, pricelog
from tests.test_ownlive import _db

DAY = "2026-12-28"


def _race(rid, day, runners, typ="Hurdle", reg="GB"):
    """runners: (id, position, lengths, rpr, mark)"""
    return {"race_id": rid, "date": day, "off_dt": f"{day}T13:40:00+00:00", "course": "Taunton", "type": typ, "race_name": "X Handicap Hurdle", "going": "Soft", "dist_y": 4400, "class": "Class 4", "region": reg,
            "runners": [{"horse_id": h, "horse": f"Horse {h}", "position": str(p), "ovr_btn": str(b), "rpr": str(r), "or": str(m), "sp_dec": "5", "weight_lbs": "150", "comment": ""} for h, p, b, r, m in runners]}


def _past():
    """k ran 3 lengths behind the star in March, the star has won off a rating of 135 since; k has run once since, on `last`."""
    return [_race("a", "2026-03-10", [("star", 1, 0, 118, 110), ("k", 2, 3, 114, 112), ("w", 3, 4, 113, 112), ("up", 4, 5, 112, 100), ("old", 5, 5.5, 112, 112), ("dud", 6, 40, 70, 112)]),
            _race("b", "2026-05-01", [("star", 1, 0, 135, 125)]), _race("c", "2026-11-20", [("w", 1, 0, 115, 112)]), _race("d", "2026-10-01", [("old", 6, 30, 80, 112)]),
            _race("e", "2026-12-10", [(h, 5 + i, 20, 90, 112) for i, h in enumerate(("k", "w", "up", "dud"))]), _race("nh", "2026-12-20", [("old", 5, 20, 80, 0)], typ="NH Flat")]


CARD = {"race_id": "t", "runners": [{"horse_id": h, "ofr": m} for h, m in (("k", "112"), ("w", "112"), ("up", "112"), ("old", "112"), ("dud", "112"))]}


def _log(h, day=DAY, rid="t"):
    row = dict(day=day, race=rid, course="Taunton", off="13:40", ours=5.0, best=8.0, bookie="Coral", main={"Coral": 8.0}, bet=True, whole=True)
    ownlive.log(h.db, [row | {"hid": x, "horse": f"Horse {x}"} for x in ("k", "w", "up", "old", "dud")], "GB")


def test_marks_the_tests_horses_and_nothing_else(tmp_path):
    h = _db(tmp_path / "history.sqlite", _past())
    assert om.mark(h.db, [CARD]) == 0 and om.score(h) == ""                              # nothing logged
    _log(h)
    before = h.db.execute("SELECT * FROM ownlive").fetchall()
    assert om.mark(h.db, [{"race_id": "other", "runners": []}]) == 0 and om.mark(h.db, [CARD]) == 1 and om.mark(h.db, [CARD]) == 0
    got = dict(h.db.execute("SELECT horse_id, old FROM ownold"))
    assert got == {"k": 1, "w": 0, "up": 0, "old": 0, "dud": 0}                          # won since · mark gone up · 88 days off, bumpers don't count · never close
    runs, field = fg.careers(h.db, "2025-01-01", "2027-01-01")
    for x, on in got.items():                                                            # the test's own function says the same, with later races on file too
        a, unwon, low = fg.ability(x, DAY, 112.0, runs, field)
        assert x == "old" or bool(np.nan_to_num(a, nan=-99) >= fg.CLEAR and unwon and low) == bool(on)
    t = ownlive.tonight(h.db, DAY)
    assert "Horse k ⭐ 🔥\n" in t and t.count("🔥") == 2 and "🔥 = good old form" in t
    assert h.db.execute("SELECT * FROM ownlive").fetchall() == before                    # the bets themselves never change


def test_old_days_are_marked_from_results_and_scored_apart(tmp_path):
    h = _db(tmp_path / "history.sqlite", _past())
    _log(h)
    res = _race("t", DAY, [("k", 1, 0, 120, 112), ("w", 2, 1, 110, 112), ("up", 3, 2, 110, 112), ("old", 4, 5, 110, 112), ("dud", 5, 9, 110, 112)])
    pricelog.ensure(h.db)
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES ('t',?,?)", (DAY, json.dumps(res)))
    for n, x in enumerate(("k", "w", "up", "old", "dud")):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", n, f"Horse {x}", 5.0 if x == "k" else 10.0))
    assert om.mark(h.db, (rc for _d, rc in h.races())) == 1
    s = om.score(h).split("\n")
    assert "GOOD OLD FORM (1 of 100): 1 bets" in s[0] and "worth +60.0%" in s[0] and "the rest: 4 bets" in s[1] and "worth -20.0%" in s[1]
    assert "Horse k ⭐ 🔥: took 8" in ownlive.daysheet(h, DAY) and "Horse w ⭐: took 8" in ownlive.daysheet(h, DAY)
