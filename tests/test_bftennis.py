import json

from bbbot import bftennis as bt
from bbbot import tennis as tn

T0 = 1_700_000_000_000  # ms
START = "2023-11-14T22:13:20.000Z"  # = T0 / 1000 s


def _defn(inplay=False, status=("ACTIVE", "ACTIVE"), names=("Novak Djokovic", "Andy Murray")):
    return {"marketType": "MATCH_ODDS", "marketTime": START, "eventName": f"{names[0]} v {names[1]}",
            "countryCode": "GB", "inPlay": inplay,
            "runners": [{"id": 1, "name": names[0], "sortPriority": 1, "status": status[0]},
                        {"id": 2, "name": names[1], "sortPriority": 2, "status": status[1]}]}


def _lines(msgs):
    return [json.dumps(m) for m in msgs]


def test_parse_prematch_only():
    h = 3600 * 1000
    msgs = [
        {"pt": T0 - 5 * h, "mc": [{"id": "1.5", "marketDefinition": _defn(), "rc": [{"id": 1, "ltp": 1.5},
                                                                                     {"id": 2, "ltp": 2.8}]}]},
        {"pt": T0 - 1 * h, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 1.4}, {"id": 2, "ltp": 3.1}]}]},
        # followed-by: goes in-play 90 min after the scheduled start; last pre-match trade at +80 min
        {"pt": T0 + 80 * 60000, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 1.33}]}]},
        {"pt": T0 + 90 * 60000, "mc": [{"id": "1.5", "marketDefinition": _defn(inplay=True)}]},
        {"pt": T0 + 100 * 60000, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 4.0}]}]},  # in-play: ignored
        {"pt": T0 + 200 * 60000, "mc": [{"id": "1.5", "marketDefinition": _defn(True, ("LOSER", "WINNER"))}]},
    ]
    r = bt.parse(_lines(msgs))
    mid, day, start, event, p1, p2, cc, winner, e1, e2, pre1, pre2, ticks = r
    assert mid == "1.5" and p1 == "Novak Djokovic" and winner == 1
    assert (e1, e2) == (1.5, 2.8)  # 2 h before the scheduled start
    assert (pre1, pre2) == (1.33, 3.1)  # last before in-play, not the in-play 4.0
    assert ticks == 5


def test_parse_skips_doubles_and_other_markets():
    d = _defn(names=("Murray/Salisbury", "Ram/Krajicek"))
    assert bt.parse(_lines([{"pt": T0, "mc": [{"id": "1.6", "marketDefinition": d}]}])) is None
    d = _defn()
    d["marketType"] = "SET_BETTING"
    assert bt.parse(_lines([{"pt": T0, "mc": [{"id": "1.7", "marketDefinition": d}]}])) is None


def test_link_both_orders_and_void(tmp_path):
    db = tn.connect(str(tmp_path / "t.sqlite"))
    db.executemany("INSERT INTO tbf VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
        # Betfair lists the eventual LOSER first -> flipped
        ("1.1", "2023-01-03", "", "", "Andy Murray", "Novak Djokovic", "QA", 1, 4.0, 1.3, 4.4, 1.25, 40),
        # walkover: no winner -> linked but not usable
        ("1.2", "2023-01-05", "", "", "Iga Swiatek", "Coco Gauff", "QA", None, 1.5, 2.6, 1.5, 2.6, 10),
    ])
    db.executemany("INSERT INTO todds (tour, mdate, winner, loser, psw, psl) VALUES (?,?,?,?,?,?)", [
        ("ATP", "2023-01-04", "Djokovic N.", "Murray A.", 1.27, 4.1),
        ("WTA", "2023-01-05", "Swiatek I.", "Gauff C.", 1.5, 2.7),
        ("ATP", "2023-01-09", "Nadal R.", "Federer R.", 2.0, 1.9),  # no market
    ])
    out = bt.link(db)
    assert "linked 2/3" in out
    r = db.execute("SELECT market_id, ew, el, prew, prel, bf_ok FROM tbf_link WHERE winner='Djokovic N.'").fetchone()
    assert r == ("1.1", 1.3, 4.0, 1.25, 4.4, 1)
    assert db.execute("SELECT bf_ok FROM tbf_link WHERE winner='Swiatek I.'").fetchone()[0] == 0


def test_purchased_warning():
    class H:
        def __init__(self, data):
            self.data = data

        def get_my_data(self):
            return self.data

    class C:
        def __init__(self, data):
            self.historic = H(data)

    class B:
        def __init__(self, data):
            self.client = C(data)

    assert bt.purchased(B([{"sport": "Soccer", "plan": "Basic Plan"}])).startswith("⚠")
    assert bt.purchased(B([{"sport": "Tennis", "plan": "Basic Plan"}])) is None


def test_probe_countries_counts_each_way():
    from datetime import date

    class H:
        def get_collection_options(self, *a, **k):
            return {"countriesCollection": [{"name": "GB", "count": 5}, {"name": "", "count": 40}]}

        def get_file_list(self, *a, countries_collection=None, **k):
            if countries_collection is None:
                return [f"f{i}" for i in range(45)]
            return [f"f{i}" for i in range(5 + 40 * ("" in countries_collection))]

    class B:
        client = type("C", (), {"historic": H()})()

    bt.SLEEP = 0
    out = bt.probe_countries(B(), date(2026, 11, 12))
    assert "no country filter: 45 files" in out and "country list + blank: 45 files" in out
    assert "''" in out


def test_download_lists_without_country_filter(tmp_path):
    from datetime import date
    seen = []

    class H:
        def get_file_list(self, *a, **k):
            seen.append(k)
            return []

    class B:
        client = type("C", (), {"historic": H()})()

        def keep_alive(self):
            pass

    db = tn.connect(str(tmp_path / "t.sqlite"))
    bt.SLEEP = 0
    assert bt.download(db, B(), date(2026, 11, 1), date(2026, 11, 3)) == 0
    assert len(seen) == 3 and all("countries_collection" not in k for k in seen)
