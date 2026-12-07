import sqlite3
from datetime import date

from bbbot import cards


class H:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")


class Api:
    def _get(self, path, **p):
        rcs = [{"race_id": f"{p['date']}-{i}", "region": "GB" if i < 3 else "FR",
                "runners": [{"horse_id": "a", "odds": [{"decimal": "4.0", "history": [{"decimal": "5.0"}]}],
                             "wind_surgery": "y" if i == 0 else ""}]} for i in range(4)]
        return {"racecards": rcs, "total": 4}


def test_download_and_coverage():
    h = H()
    n = cards.download(h, Api(), start=date(2025, 1, 1), end=date(2025, 1, 2))
    assert n == 6
    assert cards.download(h, Api(), start=date(2025, 1, 1), end=date(2025, 1, 2)) == 0  # resumed
    cov = cards.coverage(h)
    assert "6 races" in cov and "price history: 6" in cov and "example history" in cov


def test_cardx_build_and_lookup():
    import json
    import zlib
    from bbbot.cardfx import _km, build, lookup
    h = H()
    cards._ensure(h.db)
    rc = {"race_id": "r1", "region": "GB", "course": "Newbury", "off_dt": "2025-06-10T18:40:00+01:00",
          "prize": "£12,000",
          "runners": [{"horse_id": "a", "trainer_id": "t1", "trainer_location": "Lambourn, Berks",
                       "wind_surgery": "y", "wind_surgery_run": "2", "prev_trainers": [{"t": 1}],
                       "medical": [{"date": "2025-01-01", "type": "Wind Surgery"}],
                       "odds": [{"decimal": "9", "updated": "2025-06-10 18:31:04"},
                                {"decimal": "10", "updated": "2025-06-10 18:30:00"}]}]}
    h.db.execute("INSERT INTO cards VALUES ('r1','2025-06-10',?)", (zlib.compress(json.dumps(rc).encode()),))
    txt = build(h, do_geo=False)
    assert "cardx: 1 runners" in txt
    x = lookup(h.db, "r1", "a")
    assert x["bookie"] == 10 and x["wind_run"] == "2" and x["new_yard"] == 1 and x["prize"] == 12000
    assert 50 < _km((51.5, -1.5), (51.4, -2.4)) < 70
