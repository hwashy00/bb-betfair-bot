import json
import pathlib
import tempfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from bbbot.factors import build_index
from bbbot.history import History


def _rc(rid, day, runners, course="Newbury"):
    return {"race_id": rid, "date": day, "off_dt": day + "T14:00:00+00:00", "course": course, "type": "Hurdle",
            "race_name": "Handicap Hurdle", "going": "Soft", "dist_f": "16f", "region": "GB", "class": "Class 4",
            "runners": runners}


def test_probation_matches_logs_and_settles():
    from bbbot import probation

    h = History(str(pathlib.Path(tempfile.mkdtemp()) / "h.sqlite"))
    d = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
    rc = _rc("r1", d(30), [{"horse_id": "x", "horse": "Xavi", "position": "8", "ovr_btn": "25", "or": "106", "bsp": "12"}])
    h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], rc["date"], json.dumps(rc)))
    h.db.commit()
    build_index(h)
    today = {"race_id": "r9", "region": "GB", "course": "Newbury", "type": "Hurdle", "race_name": "Handicap Hurdle",
             "going": "Soft", "distance_f": "16", "race_class": "Class 4", "off_time": "2:10",
             "runners": [{"horse_id": "x", "horse": "Xavi", "ofr": "106", "lbs": "150", "odds": [{"decimal": "4"}]}]}
    angles = [["race: class = Class 4 handicap", "price = 3-5"], ["price = <3"]]
    picks = probation.todays(h, SimpleNamespace(racecards=lambda *a: [today]), angles, date.today().isoformat())
    assert [p["angle"] for p in picks] == ["race: class = Class 4 handicap + price = 3-5"]
    probation.log(h, picks, date.today().isoformat())
    res = _rc("r9", date.today().isoformat(), [{"horse_id": "x", "position": "1", "bsp": "5"}])
    h.db.execute("INSERT INTO races VALUES (?,?,?)", ("r9", res["date"], json.dumps(res)))
    h.db.commit()
    rep = probation.report(h)
    assert "1 horses settled · 1 won" in rep and "+300.0%" in rep
