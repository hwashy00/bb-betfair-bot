import json

from bbbot import bffb
from bbbot import football as fb
from bbbot import formscan as fs


def _stream():
    d = {"marketType": "MATCH_ODDS", "eventName": "Man Utd v Chelsea", "marketTime": "2023-03-04T15:00:00.000Z",
         "countryCode": "GB", "runners": [
             {"id": 1, "name": "Man Utd", "sortPriority": 1, "status": "ACTIVE"},
             {"id": 2, "name": "Chelsea", "sortPriority": 2, "status": "ACTIVE"},
             {"id": 3, "name": "The Draw", "sortPriority": 3, "status": "ACTIVE"}]}
    final = json.loads(json.dumps(d))
    for r in final["runners"]:
        r["status"] = "WINNER" if r["id"] == 1 else "LOSER"
    t9 = 1677920400000  # 2023-03-04 09:00 UK
    msgs = [{"pt": t9 - 3600000, "mc": [{"id": "1.5", "marketDefinition": d,
                                         "rc": [{"id": 1, "ltp": 2.2}, {"id": 2, "ltp": 3.4}, {"id": 3, "ltp": 3.5}]}]},
            {"pt": t9 + 5 * 3600000 + 30 * 60000, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 2.1}]}]},  # 14:30
            {"pt": t9 + 5 * 3600000 + 57 * 60000, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 2.0}]}]},  # 14:57
            {"pt": t9 + 7 * 3600000, "mc": [{"id": "1.5", "marketDefinition": final, "rc": [{"id": 1, "ltp": 1.01}]}]}]
    return [json.dumps(m) for m in msgs]


def test_parse_match_odds_snapshots():
    row = bffb.parse(_stream())
    mid, day, ko, event, home, away, cc, winner, hm, dm, am, h60, d60, a60, h5, d5, a5 = row
    assert (day, home, away, cc, winner) == ("2023-03-04", "Man Utd", "Chelsea", "GB", 0)
    assert (hm, dm, am) == (2.2, 3.5, 3.4)      # 9am: home, draw, away
    assert h60 == 2.2 and h5 == 2.1            # 14:00 -> still 2.2; 14:55 -> 2.1 (the 14:57 tick is later)


def test_link_and_formscan_uses_betfair(tmp_path):
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    db.execute("INSERT INTO bf_mo VALUES (" + ",".join("?" * 17) + ")", bffb.parse(_stream()))
    row = dict.fromkeys(fb.FIELDS)
    row.update(season="2223", div="E0", date="2023-03-04", home="Man United", away="Chelsea", fthg=2, ftag=0)
    db.execute(f"INSERT INTO fb VALUES ({','.join('?' * len(fb.FIELDS))})", tuple(row[f] for f in fb.FIELDS))
    db.commit()
    assert "linked 1/1" in bffb.link(db)
    r = fs._rows(db, "E0")[0]
    assert r["bf_h5"] == 2.1 and r["bf_hm"] == 2.2
    pl = fs._book_pl(r, 0, True)
    assert abs(pl["BF -5min"] - 1.1 * (1 - fs.COMM)) < 1e-9


def test_grid_runs(tmp_path):
    from tests.test_formscan import test_run_report
    test_run_report(tmp_path)
    txt = fs.grid(str(tmp_path / "f.sqlite"))
    assert "w5 short≥3 sot≥0.0:" in txt and "ROBUSTNESS" in txt
