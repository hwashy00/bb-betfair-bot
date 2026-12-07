import json
import random
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from bbbot.factors import build_index
from bbbot.history import History
from bbbot.tissue import fit, price_card
from tests.test_factors import _race


def _hist(tmp_path):
    rng = random.Random(3)
    h = History(str(tmp_path / "t.sqlite"))
    horses = [f"h{i}" for i in range(10)]
    for i in range(60):
        day = (date.today() - timedelta(days=300 - i * 4)).isoformat()
        rc = _race(i, day, horses, rng)
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, json.dumps(rc)))
    h.db.execute("CREATE TABLE careers (horse_id TEXT PRIMARY KEY, fetched TEXT, n INTEGER, raw TEXT)")
    old = [_race(500 + k, (date.today() - timedelta(days=700 - k * 5)).isoformat(), horses, rng) for k in range(60)]
    h.db.execute("INSERT INTO careers VALUES ('h1','x',60,?)", (json.dumps(old),))
    h.db.commit()
    build_index(h)
    return h


def test_fit_and_card(tmp_path):
    h = _hist(tmp_path)
    path = str(tmp_path / "tissue.json")
    txt = fit(h, path, since="2000-01-01")
    assert "TISSUE CHECK" in txt and json.load(open(path))["weights"]

    off = datetime.now(timezone.utc) + timedelta(hours=1)
    rc = {"course": "Newbury", "type": "Hurdle", "race_name": "Handicap Hurdle", "going": "Soft", "region": "GB",
          "distance_f": "16", "off_dt": off.isoformat(),
          "runners": [{"horse_id": f"h{i}", "horse": f"Horse {'ABCD'[i]} (IRE)", "ofr": "105", "lbs": "150"} for i in range(4)]}
    api = SimpleNamespace(racecards=lambda: [rc])
    book = {"venue": "Newbury", "start": off, "matched": 1000.0,
            "runners": {f"horse{'abcd'[i]}": (3.0 + i, 3.2 + i) for i in range(4)}}
    import bbbot.tissue as T
    T.betfair_win_books = lambda bf, c: [book]
    card = price_card(h, api, None, path)
    assert "Newbury" in card and " vs " in card
