import json
import sqlite3
from collections import Counter
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from bbbot import dartsbf as d

UK = ZoneInfo("Europe/London")
T0 = int(datetime(2026, 11, 15, 13, 0, tzinfo=UK).timestamp() * 1000)  # placeholder start time
MIN = 60_000


def _defn(etype=3503, inplay=False, status=("ACTIVE", "ACTIVE"), names=("Josh Rock", "Kevin Doets"), mtype="MATCH_ODDS",
          hc=(0, 0)):
    return {"eventTypeId": etype, "eventId": "36320519", "eventName": f"{names[0]} v {names[1]}", "marketType": mtype,
            "name": "Match Odds", "countryCode": "GB", "marketTime": "2026-11-15T13:00:00.000Z", "inPlay": inplay,
            "runners": [{"id": 1, "name": names[0], "status": status[0], "hc": hc[0]},
                        {"id": 2, "name": names[1], "status": status[1], "hc": hc[1]}]}


def _lines(msgs):
    return [json.dumps(m) for m in msgs]


def test_parse_darts_prematch_prices():
    msgs = [
        {"pt": T0 - 26 * 60 * MIN, "mc": [{"id": "1.9", "marketDefinition": _defn(), "rc": [{"id": 1, "ltp": 1.6}]}]},
        {"pt": T0 - 4 * 60 * MIN, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.5}, {"id": 2, "ltp": 2.7}]}]},
        # whole session listed at 13:00 - this match really started at 16:10; last pre-play trade 16:00
        {"pt": T0 + 180 * MIN, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.4}]}]},
        {"pt": T0 + 190 * MIN, "mc": [{"id": "1.9", "marketDefinition": _defn(inplay=True)}]},
        {"pt": T0 + 200 * MIN, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 9.0}]}]},  # in-play: ignored
        {"pt": T0 + 260 * MIN, "mc": [{"id": "1.9", "marketDefinition": _defn(inplay=True, status=("WINNER", "LOSER"))}]},
    ]
    market, rows, ip = d.parse(_lines(msgs))
    assert ip == [("1.9", 1, 10, 9.0)]  # in-play path: 9.0 traded 10 min after the off
    assert market[0] == "1.9" and market[1] == "36320519" and market[2] == "MATCH_ODDS"
    assert market[3] == "2026-11-15" and market[5].startswith("2026-11-15T16:10") and market[9] == 0
    r1 = rows[0]
    assert r1[2] == "Josh Rock" and r1[4] == 1
    assert r1[5] == 1.6 and r1[6].startswith("2026-11-14")  # opening price, day before
    assert r1[7] == 1.5  # last by 10:00 on the day (09:00 trade)
    assert r1[8] == 1.4 and r1[10] == 3  # last before in-play, 3 pre-play trades
    assert rows[1][8] == 2.7 and rows[1][4] == 0


def test_parse_skips_other_sports():
    msgs = [{"pt": T0, "mc": [{"id": "1.8", "marketDefinition": _defn(etype=7522), "rc": [{"id": 1, "ltp": 2.0}]}]}]
    assert d.parse(_lines(msgs)) is None


def test_team_events_flagged():
    msgs = [{"pt": T0 - MIN, "mc": [{"id": "1.7", "marketDefinition": _defn(names=("South Africa", "New Zealand")),
                                     "rc": [{"id": 1, "ltp": 2.0}]}]}]
    assert d.parse(_lines(msgs))[0][9] == 1
    assert d.is_team(["Michael Smith & Nathan Aspinall", "x"]) and not d.is_team(["Luke Littler", "Luke Humphries"])


def test_handicap_lines_kept_apart():
    defn = _defn(mtype="HANDICAP", hc=(-2.5, 2.5))
    msgs = [{"pt": T0 - MIN, "mc": [{"id": "1.6", "marketDefinition": defn,
                                     "rc": [{"id": 1, "hc": -2.5, "ltp": 1.9}, {"id": 2, "hc": 2.5, "ltp": 2.05}]}]}]
    market, rows, ip = d.parse(_lines(msgs))
    assert ip == []
    assert market[2] == "HANDICAP"
    assert [(r[3], r[8]) for r in rows] == [(-2.5, 1.9), (2.5, 2.05)]


def test_event_of_path():
    assert d.event_of("/xds_nfs/edp_processed/BASIC/2026/Nov/4/36265813/1.264875632.bz2") == "36265813"
    assert d.event_of("1.2.bz2") is None


class _Hist:
    def __init__(self, files):
        self.files, self.downloaded = files, []

    def get_file_list(self, *a, **k):
        return list(self.files)

    def download_file(self, path, store_directory):
        import bz2
        import os
        self.downloaded.append(path)
        etype = 3503 if "dart" in path else 7522
        local = os.path.join(store_directory, path.replace("/", "_"))
        msgs = [{"pt": T0 - MIN, "mc": [{"id": path[-6:], "marketDefinition": _defn(etype=etype),
                                         "rc": [{"id": 1, "ltp": 1.5}]}]}]
        with bz2.open(local, "wt") as fh:
            fh.write("\n".join(json.dumps(m) for m in msgs))
        return local


def test_download_resumes_and_keeps_only_darts(monkeypatch):
    monkeypatch.setattr(d, "SLEEP", 0)
    db = sqlite3.connect(":memory:")
    hist = _Hist(["/B/2026/Nov/15/111/dart-1.bz2", "/B/2026/Nov/15/222/esp-1.bz2"])
    bf = mock.Mock()
    bf.client.historic = hist
    n = d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15))
    assert n == 2 and db.execute("SELECT COUNT(*) FROM dbf").fetchone()[0] == 1
    assert d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15)) == 0  # resumable: nothing new
    # extra pass: only files whose path event id is a known darts event
    db.execute("UPDATE dbf SET event_id='111'")
    hist.files = ["/B/2026/Nov/15/111/dart-h.bz2", "/B/2026/Nov/15/999/dart-x.bz2"]
    hist.downloaded.clear()
    assert d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15), extra=True, errors=Counter()) == 1
    assert hist.downloaded == ["/B/2026/Nov/15/111/dart-h.bz2"]
    assert "MATCH_ODDS: 2 markets" in d.summary(db)


@pytest.mark.parametrize("argv", [["dartsbfdl", "--from=2016-01-01"], ["dartsbfdl", "--extra", "--to=2026-12-10"],
                                  ["dartsbfdl", "--summary"]])
def test_cli_flags(argv):
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsbfdl", lambda c: called.append(c)):
        m.main(argv)
    assert called


def test_fetch_retries_non_bz2_then_reads(monkeypatch, tmp_path):
    import bz2
    import os
    monkeypatch.setattr(d, "RETRY_WAIT", 0)
    calls = []

    class H:
        def get_file_list(self, *a, **k):
            return ["/B/2026/Nov/15/111/dart-1.bz2"]

        def download_file(self, path, store_directory):
            calls.append(path)
            local = os.path.join(store_directory, "f.bz2")
            if len(calls) == 1:
                open(local, "w").write("<html>Too many requests</html>")
            else:
                msgs = [{"pt": T0 - MIN, "mc": [{"id": "1.5", "marketDefinition": _defn(),
                                                 "rc": [{"id": 1, "ltp": 1.5}]}]}]
                with bz2.open(local, "wt") as fh:
                    fh.write("\n".join(json.dumps(m) for m in msgs))
            return local

    bf = mock.Mock()
    bf.client.historic = H()
    db = sqlite3.connect(":memory:")
    errors = Counter()
    assert d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15), errors=errors) == 1
    assert len(calls) == 2 and not errors
    assert db.execute("SELECT COUNT(*) FROM dbf").fetchone()[0] == 1


def test_fetch_gives_up_with_reason(monkeypatch):
    import os
    monkeypatch.setattr(d, "RETRY_WAIT", 0)

    class H:
        def get_file_list(self, *a, **k):
            return ["/B/2026/Nov/15/111/dart-1.bz2"]

        def download_file(self, path, store_directory):
            local = os.path.join(store_directory, "f.bz2")
            open(local, "w").write("<html>Too many requests</html>")
            return local

    bf = mock.Mock()
    bf.client.historic = H()
    db = sqlite3.connect(":memory:")
    errors = Counter()
    assert d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15), errors=errors) == 0
    assert any("not bz2: <html>Too many requests" in k for k in errors)
    assert db.execute("SELECT COUNT(*) FROM dbf_files").fetchone()[0] == 0  # not marked done: retried next run


def test_withdrawn_runner_kept_and_reported():
    msgs = [{"pt": T0 - MIN, "mc": [{"id": "1.4", "marketDefinition": _defn(status=("ACTIVE", "REMOVED")),
                                     "rc": [{"id": 1, "ltp": 1.5}]}]}]
    market, rows, _ = d.parse(_lines(msgs))
    assert [r[4] for r in rows] == [0, -1]
    db = sqlite3.connect(":memory:")
    d.ensure(db)
    db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")", market)
    db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")", rows)
    s = d.summary(db)
    assert "withdrawn runners (won=-1): 1" in s and "by runners stored: 2:1" in s


def test_inplay_path_one_price_per_minute_and_stored():
    ip_at = T0 + 30 * MIN
    msgs = [{"pt": T0, "mc": [{"id": "1.3", "marketDefinition": _defn(), "rc": [{"id": 1, "ltp": 1.5}]}]},
            {"pt": ip_at, "mc": [{"id": "1.3", "marketDefinition": _defn(inplay=True)}]},
            {"pt": ip_at + 20_000, "mc": [{"id": "1.3", "rc": [{"id": 1, "ltp": 1.8}, {"id": 2, "ltp": 2.2}]}]},
            {"pt": ip_at + 50_000, "mc": [{"id": "1.3", "rc": [{"id": 1, "ltp": 2.6}]}]},  # same minute: last wins
            {"pt": ip_at + 3 * MIN, "mc": [{"id": "1.3", "rc": [{"id": 1, "ltp": 1.3}]}]}]
    market, rows, ip = d.parse(_lines(msgs))
    assert rows[0][8] == 1.5 and rows[0][10] == 1  # pre-match untouched by in-play trades
    assert sorted(ip) == [("1.3", 1, 0, 2.6), ("1.3", 1, 3, 1.3), ("1.3", 2, 0, 2.2)]
    db = sqlite3.connect(":memory:")
    d.ensure(db)
    db.executemany("INSERT INTO dbf_ip VALUES (?, ?, ?, ?)", ip)
    assert "in-play paths: 1 markets, 3 minute prices" in d.summary(db)


def test_extra_all_types_lists_without_type_filter(monkeypatch):
    monkeypatch.setattr(d, "SLEEP", 0)
    seen = {}

    class H(_Hist):
        def get_file_list(self, *a, **k):
            seen.update(k)
            return list(self.files)

    db = sqlite3.connect(":memory:")
    d.ensure(db)
    db.execute("INSERT INTO dbf VALUES ('1.0','111','MATCH_ODDS','2026-11-15','','','x','Match Odds','GB',0)")
    bf = mock.Mock()
    bf.client.historic = H(["/B/2026/Nov/15/111/dart-t.bz2", "/B/2026/Nov/15/999/dart-z.bz2"])
    n = d.download(db, bf, date(2026, 11, 15), date(2026, 11, 15), extra=True, all_types=True)
    assert seen["market_types_collection"] is None and n == 1
    assert "side markets" in d.summary(db) or "MATCH_ODDS" in d.summary(db)
