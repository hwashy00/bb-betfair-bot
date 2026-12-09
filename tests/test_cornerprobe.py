import bz2
import json
import os

from bbbot import cornerprobe as cp


class _Betting:
    def list_market_types(self, filter, lightweight):
        return [{"marketType": "MATCH_ODDS", "marketCount": 900}, {"marketType": "CORNER_ODDS", "marketCount": 40},
                {"marketType": "OVER_UNDER_25", "marketCount": 880}]

    def list_market_catalogue(self, filter, market_projection, sort, max_results, lightweight):
        assert filter["marketTypeCodes"] == ["CORNER_ODDS"]
        return [{"marketName": "Corners Over/Under 10.5", "totalMatched": 812.5,
                 "competition": {"name": "English Premier League"}, "event": {"name": "Arsenal v Spurs"}},
                {"marketName": "Corners Over/Under 10.5", "totalMatched": 3.0,
                 "competition": {"name": "Belgian Pro League"}, "event": {"name": "Genk v Gent"}}]


def _stream(path):
    msgs = [{"pt": 1, "mc": [{"id": "1.2", "marketDefinition": {
        "eventName": "Arsenal v Spurs", "name": "Corners Over/Under 10.5", "marketTime": "2026-11-07T15:00:00.000Z",
        "runners": [{"id": 11, "name": "Under 10.5", "status": "WINNER"}, {"id": 12, "name": "Over 10.5", "status": "LOSER"}]},
        "rc": [{"id": 11, "ltp": 1.9}, {"id": 12, "ltp": 2.1}]}]},
        {"pt": 1762527000000, "mc": [{"id": "1.2", "rc": [{"id": 11, "ltp": 1.85}]}]}]
    with bz2.open(path, "wt") as fh:
        fh.write("\n".join(json.dumps(m) for m in msgs))


class _Historic:
    def __init__(self, tmp):
        self.tmp = tmp

    def get_my_data(self):
        return [{"sport": "Soccer", "plan": "Basic Plan", "forDate": "2026-11-01T00:00:00"},
                {"sport": "Horse Racing", "plan": "Basic Plan", "forDate": "2024-01-01T00:00:00"}]

    def get_collection_options(self, *a, **k):
        return {"marketTypesCollection": [{"name": "MATCH_ODDS", "count": 5000}, {"name": "CORNER_ODDS", "count": 300}]}

    def get_file_list(self, *a, market_types_collection=None, **k):
        assert market_types_collection == ["CORNER_ODDS"]
        return ["/xds_nfs/hdfs_supreme/BASIC/2026/Nov/7/1/1.2.bz2"]

    def download_file(self, path, store_directory):
        p = os.path.join(store_directory, "1.2.bz2")
        _stream(p)
        return p


class _Client:
    def __init__(self, tmp):
        self.betting, self.historic = _Betting(), _Historic(tmp)


class _BF:
    def __init__(self, tmp):
        self.client = _Client(tmp)


def test_live_probe_lists_corner_markets(tmp_path):
    txt = cp.live_probe(_BF(tmp_path))
    assert "Corner types: CORNER_ODDS" in txt and "English Premier League" in txt and "£812" in txt


def test_hist_probe_reads_a_sample_file(tmp_path):
    from datetime import date
    txt = cp.hist_probe(_BF(tmp_path), date(2026, 11, 1))
    assert "Soccer · Basic Plan" in txt and "CORNER_ODDS (300)" in txt
    assert "Arsenal v Spurs" in txt and "Under 10.5 1.85✓" in txt and "Over 10.5 2.1" in txt


def test_no_soccer_data_message(tmp_path):
    bf = _BF(tmp_path)
    bf.client.historic.get_collection_options = lambda *a, **k: {"marketTypesCollection": []}
    from datetime import date
    assert "add the free Soccer BASIC" in cp.hist_probe(bf, date(2026, 11, 1))
