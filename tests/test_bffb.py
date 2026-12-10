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
            {"pt": t9 + 6 * 3600000, "mc": [{"id": "1.5", "marketDefinition": dict(d, inPlay=True)}]},     # 15:00 KO
            {"pt": t9 + 6 * 3600000 + 20 * 60000, "mc": [{"id": "1.5", "rc": [{"id": 1, "ltp": 1.4}]}]},    # goal 20'
            {"pt": t9 + 7 * 3600000 + 55 * 60000, "mc": [{"id": "1.5", "marketDefinition": dict(final, status="CLOSED"),
                                                          "rc": [{"id": 1, "ltp": 1.01}]}]}]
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


def test_parallel_download_is_resumable(tmp_path):
    import bz2 as _bz2
    from datetime import date

    class Hist:
        def __init__(self):
            self.got = []

        def get_file_list(self, *a, **k):
            return [f"/x/{i}.bz2" for i in range(7)]

        def download_file(self, path, store_directory):
            self.got.append(path)
            p = f"{store_directory}/{path.split('/')[-1]}"
            with _bz2.open(p, "wt") as fh:
                fh.write("\n".join(_stream()))
            return p

    class BF:
        def __init__(self):
            self.client = type("C", (), {"historic": Hist()})()

        def keep_alive(self):
            pass

    db = fb.connect(str(tmp_path / "f.sqlite"))
    bf = BF()
    assert bffb.download(db, bf, date(2023, 3, 1), date(2023, 3, 31)) == 7
    assert db.execute("SELECT COUNT(*) FROM bf_mo_files").fetchone()[0] == 7
    assert db.execute("SELECT COUNT(*) FROM bf_mo").fetchone()[0] == 1  # same market id in every fake file
    bf2 = BF()
    assert bffb.download(db, bf2, date(2023, 3, 1), date(2023, 3, 31)) == 0 and bf2.client.historic.got == []


def test_month_refused_falls_back_to_days(tmp_path):
    from collections import Counter
    from datetime import date

    calls = []

    class H:
        def get_file_list(self, sport, plan, d1, m1, y1, d2, m2, y2, **k):
            calls.append((d1, d2))
            if d1 != d2:
                raise RuntimeError("Status code error: 400")
            return [f"/x/{d1}.bz2"] if d1 in ("3", "4") else []

    bffb.SLEEP = 0
    bf = type("B", (), {"client": type("C", (), {"historic": H()})()})()
    errs = Counter()
    files = bffb._file_list(bf, date(2023, 3, 1), date(2023, 3, 31), errs)
    assert files == ["/x/3.bz2", "/x/4.bz2"]
    assert errs and next(iter(errs)).startswith("month list: Status code error: 400")


def test_inplay_path_kept(tmp_path):
    row = bffb.parse(_stream())
    ip = bffb.parse.last_ip
    assert row and ip and ip[0] == "1.5" and ip[2] > 100
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    bffb._flush(db, [row], [("/x/1.5.bz2",)], [ip])
    path = bffb.inplay(db, "1.5")
    assert path[0] == [2.0, 3.5, 3.4]      # at kick-off: last pre-match prices (home 2.0 at 14:57)
    assert path[19][0] == 2.0 and path[20][0] == 1.4   # the 20th-minute goal shows as a price jump
    assert path[-1][0] == 1.01


def test_2016_files_get_refetched_once_for_inplay(tmp_path):
    from datetime import date
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    row = bffb.parse(_stream())
    bffb._flush(db, [row], [("/x/1.5.bz2",)])          # stored before in-play existed: no bf_ip row
    got = []

    class H:
        def get_file_list(self, *a, **k):
            return ["/x/1.5.bz2"]

        def download_file(self, path, store_directory):
            import bz2 as _b
            got.append(path)
            p = f"{store_directory}/1.5.bz2"
            with _b.open(p, "wt") as fh:
                fh.write("\n".join(_stream()))
            return p

    bf = type("B", (), {"client": type("C", (), {"historic": H()})(), "keep_alive": lambda self: None})()
    bffb.download(db, bf, date(2023, 3, 1), date(2023, 3, 31))
    assert got == ["/x/1.5.bz2"] and bffb.inplay(db, "1.5")
    got.clear()
    bffb.download(db, bf, date(2023, 3, 1), date(2023, 3, 31))
    assert got == []                                       # now complete - not fetched again


def test_daily_lists_catch_what_a_month_list_misses():
    from collections import Counter
    from datetime import date
    bffb.SLEEP = 0

    class H:
        def get_file_list(self, sport, plan, d1, m1, y1, d2, m2, y2, **k):
            if d1 != d2:
                return ["/x/1.bz2"]  # a 'month' answer that silently drops files
            return [f"/x/{d1}.bz2", "/x/shared.bz2"]

    bf = type("B", (), {"client": type("C", (), {"historic": H()})()})()
    files = bffb._file_list_daily(bf, date(2023, 3, 1), date(2023, 3, 3), Counter())
    assert files == sorted({"/x/1.bz2", "/x/2.bz2", "/x/3.bz2", "/x/shared.bz2"})


def test_fadegrid_runs(tmp_path):
    from tests.test_formscan import test_run_report
    test_run_report(tmp_path)
    txt = fs.fadegrid(str(tmp_path / "f.sqlite"))
    assert "A) WON k OF LAST n" in txt and "B) POINTS ABOVE" in txt and "C) BOUNCE" in txt
    assert " won 3/3 sot<+0.0 lucky team at home:" in txt
