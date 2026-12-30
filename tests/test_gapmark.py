import json

from bbbot import classmark as cm, gapmark as gm, ownlive, pricelog
from tests.test_oldmark import DAY
from tests.test_ownlive import _db


def _log(h, region, race, *horses):
    ownlive.log(h.db, [dict(day=DAY, race=race, course="Taunton", off="13:40", ours=ours, best=best, bookie="Coral", main={"Coral": best}, whole=True, bet=True, hid=hid, horse=f"Horse {hid}")
                       for hid, ours, best in horses], region)


def _world(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    _log(h, "GB", "c5", ("just", 8.0, 12.0), ("under", 8.0, 11.9))
    _log(h, "GB", "c3", ("high", 5.0, 12.0))
    _log(h, "IRE", "ire", ("irish", 6.0, 12.0))
    cm.mark(h.db, [dict(race_id="c5", race_class="Class 5", race_name="A Handicap Hurdle"), dict(race_id="c3", race_class="Class 3", race_name="B Handicap Hurdle")])
    return h


def test_the_star_is_on_the_message_and_drops_nothing(tmp_path):
    h = _world(tmp_path)
    t = ownlive.tonight(h.db, DAY)
    assert "Horse just ⭐\n" in t and "Horse under\n" in t and "Horse irish ⭐\n" in t and "Horse high" not in t and "⭐ = 50% or more above our price" in t and t.count("we say") == 3
    h.db.execute("DELETE FROM ownlive WHERE horse_id='just'")
    h.db.execute(f"DELETE FROM {ownlive.TAB['IRE']}")
    assert "⭐" not in ownlive.tonight(h.db, DAY)


def test_scored_on_the_list_only(tmp_path):
    h = _world(tmp_path)
    assert gm.score(h) == ""
    pricelog.ensure(h.db)
    for rid, hs in (("c5", ("just", "under")), ("c3", ("high",)), ("ire", ("irish",))):
        h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (rid, DAY, json.dumps(dict(race_id=rid, race_name="X Handicap Hurdle", runners=[dict(horse_id=x, horse=f"Horse {x}", position="2") for x in hs]))))
    for n, (x, sp) in enumerate((("just", 8.0), ("under", 11.9), ("high", 2.0), ("irish", 8.0))):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", n, f"Horse {x}", sp))
    s = gm.score(h).split("\n")
    assert "⭐ 50%+ ABOVE OUR PRICE, on the list (2 of 100): 2 bets," in s[0] and "worth +50.0%" in s[0] and "the rest of the list, 25% to 50%: 1 bets," in s[1] and "worth +0.0%" in s[1]
    assert "Horse just ⭐: took 12" in ownlive.daysheet(h, DAY) and "Horse under: took" in ownlive.daysheet(h, DAY)
