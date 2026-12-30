import json

from bbbot import classmark as cm, ownlive, pricelog
from tests.test_oldmark import DAY
from tests.test_ownlive import _db


def _log(h, region, race, horses, ours=8.0, best=12.0):
    row = dict(day=DAY, race=race, course="Taunton", off="13:40", ours=ours, best=best, bookie="Coral", main={"Coral": best}, whole=True, bet=True)
    ownlive.log(h.db, [row | {"hid": x, "horse": f"Horse {x}"} for x in horses], region)


CARDS = [{"race_id": "c5", "race_class": "Class 5", "race_name": "A Handicap Hurdle"}, {"race_id": "c4", "class": "Class 4", "race_name": "B Handicap Chase"},
         {"race_id": "c3", "race_class": "Class 3", "race_name": "C Handicap Hurdle"}, {"race_id": "c2", "race_class": "Class 2", "race_name": "D Handicap Chase"},
         {"race_id": "g3", "race_class": "Class 1", "race_name": "E Handicap Chase (Grade 3)"}, {"race_id": "odd", "race_class": "", "race_name": "F Handicap Hurdle"},
         {"race_id": "ire", "race_class": "Class 2", "race_name": "Irish Handicap"}]


def test_the_message_takes_gb_bets_from_class_4_and_5_only(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    assert cm.mark(h.db, CARDS) == 0 and cm.score(h) == ""
    for race in ("c5", "c4", "c3", "c2", "g3", "odd"):
        _log(h, "GB", race, [f"{race}a", f"{race}b"])
    _log(h, "IRE", "ire", ["irea"])
    before = h.db.execute("SELECT * FROM ownlive").fetchall()
    assert "Horse c3a" in ownlive.tonight(h.db, DAY)                                          # no classes saved yet: nothing is left out
    assert cm.mark(h.db, CARDS) == 5 and cm.mark(h.db, CARDS) == 0 and cm.missing(h.db) == {"odd"}
    assert cm.classes(h.db) == {(DAY, "c5"): 9, (DAY, "c4"): 8, (DAY, "c3"): 7, (DAY, "c2"): 6, (DAY, "g3"): 3}
    t = ownlive.tonight(h.db, DAY)
    for keep in ("c5a", "c5b", "c4a", "c4b", "odda", "oddb", "irea"):                         # a class we couldn't read stays in; Ireland has no classes
        assert f"Horse {keep} ⭐\n" in t
    assert all(f"Horse {x}" not in t for x in ("c3a", "c2b", "g3a")) and "13 bets from 6 GB and 1 Irish handicaps" in t and "6 left out: Class 1 to 3" in t
    assert "The other 6 are saved and scored as well" in t and h.db.execute("SELECT * FROM ownlive").fetchall() == before
    assert ownlive.tonight(h.db, DAY, 3).count("we say") == 3 and "here are the 3 furthest" in ownlive.tonight(h.db, DAY, 3)


def test_scored_apart_and_marked_from_results(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    _log(h, "GB", "c5", ["a", "b"])
    _log(h, "GB", "c3", ["c"])
    _log(h, "IRE", "ire", ["d"])
    pricelog.ensure(h.db)
    for rid, cls, hs in (("c5", "Class 5", "ab"), ("c3", "Class 3", "c"), ("ire", "", "d")):
        rc = {"race_id": rid, "class": cls, "race_name": "X Handicap Hurdle", "runners": [{"horse_id": x, "horse": f"Horse {x}", "position": "2"} for x in hs]}
        h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (rid, DAY, json.dumps(rc)))
    for n, (x, sp) in enumerate((("a", 6.0), ("b", 6.0), ("c", 24.0), ("d", 12.0))):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", n, f"Horse {x}", sp))
    assert cm.mark(h.db, (rc for _d, rc in h.races())) == 2
    s = cm.score(h).split("\n")
    assert "CLASS 4-5, GB: 2 bets" in s[0] and "worth +100.0%" in s[0] and "Class 1-3, GB (1 of 100): 1 bets" in s[1] and "worth -50.0%" in s[1] and "Ireland: 1 bets" in s[2] and "worth +0.0%" in s[2]


def test_the_evening_command_itself(tmp_path, monkeypatch, capsys):
    import sys
    from types import SimpleNamespace

    from bbbot import __main__ as m, laidmark
    h = _db(tmp_path / "history.sqlite", [])
    for race in ("c5", "c3"):
        _log(h, "GB", race, [f"{race}a"])
    h.db.commit()
    monkeypatch.setattr(ownlive, "cards", lambda _api, _day: CARDS)
    monkeypatch.setattr(laidmark, "mark", lambda *_a, **_k: 0)
    monkeypatch.setattr(ownlive, "settle", lambda *_a, **_k: [])                 # no results to fetch: the tests never go on line
    sent = []
    monkeypatch.setattr(m.Notifier if hasattr(m, "Notifier") else __import__("bbbot.notify", fromlist=["Notifier"]).Notifier, "send", lambda self, t: sent.append(t))
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), racingapi_user="", racingapi_pass="", telegram_token="", telegram_chat_id="")
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--tonight", "--preview", f"--day={DAY}"])
    m.cmd_ownlive(cfg)
    t = capsys.readouterr().out
    assert "2 GB races given their class" in t and "Horse c5a ⭐\n" in t and "Horse c3a" not in t and "1 left out: Class 1 to 3" in t and t.rstrip().endswith("FINISHED") and not sent
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--tonight", f"--day={DAY}"])
    m.cmd_ownlive(cfg)
    assert len(sent) == 1 and "1 left out: Class 1 to 3" in sent[0] and "Horse c3a" not in sent[0]
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--score", "--today", f"--day={DAY}"])
    m.cmd_ownlive(cfg)
    assert capsys.readouterr().out.rstrip().endswith("FINISHED")
