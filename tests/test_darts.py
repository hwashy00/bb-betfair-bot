from datetime import date
import pytest

from bbbot import darts


PAGE = """<html><head><title>PDC Players Championship 5 &amp; results</title><script>var x="/api/matches?id=1";</script>
</head><body><a href="display-event.php?eid=123&tna=PC5">ev</a><a href="display-event.php?eid=124&tna=PC6">ev</a>
<a href="player-profile-live.php?pid=9">p</a><table><tr><th>Player</th><th>Avg</th><th>180s</th></tr>
<tr><td>Luke Littler</td><td>101.2</td><td>4</td></tr></table></body></html>"""


def test_summarise_page():
    s = darts.summarise("DDB", "https://x", 200, PAGE)
    assert "HTTP 200" in s and "1 tables" in s
    assert "PDC Players Championship 5 & results" in s
    assert "row: Player | Avg | 180s" in s and "row: Luke Littler | 101.2 | 4" in s
    assert "display-event.php?eid=&tna= ×2" in s
    assert "180" in s.split("keywords seen:")[1]
    assert "/api/matches?id=1" in s


def test_summarise_empty_and_paywall():
    s = darts.summarise("Orakel", "https://y", 403, "<p>Please subscribe for a 1-Day Pass</p>")
    assert "HTTP 403" in s and "0 tables" in s and "subscribe / login" in s


def test_format_options_sorted_and_trimmed():
    opts = {"marketTypesCollection": [{"name": "MATCH_ODDS", "count": 50}, {"name": "HANDICAP", "count": 80}],
            "countriesCollection": [], "other": "x",
            "eventsCollection": [{"name": f"e{i}", "count": i} for i in range(20)]}
    s = darts.format_options("Darts", date(2026, 11, 1), opts)
    assert s.index("HANDICAP:80") < s.index("MATCH_ODDS:50")
    assert "eventsCollection [20]" in s and "(+5 more)" in s and "e19:19" in s
    assert "countriesCollection" not in s
    assert "(nothing returned)" in darts.format_options("Darts", date(2026, 11, 1), {})


class _Hist:
    def get_my_data(self):
        return [{"sport": "Tennis", "plan": "Basic Plan"}]

    def get_collection_options(self, sport, *a, **k):
        if sport == "Other Sports":
            raise RuntimeError("bad sport")
        return {"marketTypesCollection": [{"name": "MATCH_ODDS", "count": 7}]}


class _BF:
    class client:
        historic = _Hist()


def test_bf_probe(monkeypatch):
    monkeypatch.setattr(darts.time, "sleep", lambda s: None)
    s = darts.bf_probe(_BF(), today=date(2026, 12, 11))
    assert "Tennis / Basic Plan" in s and "Darts is not listed" in s
    assert "'Darts' 2026-11:" in s and "'Darts' 2019-06:" in s and "MATCH_ODDS:7" in s
    assert "'Other Sports' 2026-11: ERROR bad sport" in s


def test_web_probe_handles_errors(monkeypatch):
    monkeypatch.setattr(darts.time, "sleep", lambda s: None)

    class R:
        status_code, text = 200, PAGE

    calls = []

    def get(url):
        calls.append(url)
        if "orakel" in url:
            raise OSError("timeout")
        return R()

    s = darts.web_probe(get)
    assert len(calls) == len(darts.WEB_PAGES)
    assert "Darts Orakel player stats: ERROR timeout" in s and "DartsDatabase home: HTTP 200" in s


def test_own_database(tmp_path):


    class Cfg:
        db_path = str(tmp_path / "history.sqlite")

    p = darts.db_path(Cfg)
    assert p == str(tmp_path / "darts.sqlite")
    db = darts.connect(p)
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(ValueError):
        darts.connect(Cfg.db_path)


def test_db_is_its_own_file(tmp_path):
    class Cfg:
        db_path = str(tmp_path / "history.sqlite")

    path = darts.db_file(Cfg)
    assert path == str(tmp_path / "darts.sqlite")
    db = darts.connect(path)
    db.execute("CREATE TABLE t (x)")
    db.close()
    assert (tmp_path / "darts.sqlite").exists() and not (tmp_path / "history.sqlite").exists()

    with pytest.raises(ValueError):
        darts.connect(str(tmp_path / "history.sqlite"))


def test_market_head_and_sample_summary():
    import json as _j
    defn = {"eventTypeId": 3503, "eventId": "3456", "eventName": "Littler v Price", "marketType": "MATCH_ODDS",
            "countryCode": "GB", "marketTime": "2026-11-04T12:00:00.000Z", "name": "Match Odds",
            "runners": [{"name": "Luke Littler"}, {"name": "Gerwyn Price"}]}
    lines = [_j.dumps({"pt": 1, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.5}]}]}),
             _j.dumps({"pt": 2, "mc": [{"id": "1.9", "marketDefinition": defn}]})]
    h = darts.market_head(lines)
    assert h["market_id"] == "1.9" and h["eventTypeId"] == 3503 and h["runners"] == ["Luke Littler", "Gerwyn Price"]
    other = dict(h, eventTypeId=7522)
    s = darts.summarise_sample(date(2026, 11, 4), ["/BASIC/2026/Nov/4/3456/1.9.bz2", "x"],
                               [("/BASIC/2026/Nov/4/3456/1.9.bz2", h), ("x", other), ("y", None)], 1, 3.2)
    assert "2 files listed, 3 read (1 errors)" in s and "darts: 1 of 3 read" in s
    assert "Littler v Price [GB] event 3456 · in path: True" in s


def test_scripts_info_finds_embedded_json():
    page = ('<script id="__NEXT_DATA__" type="application/json">{"match":{"avg":101.2,"checkout":45}}</script>'
            '<script>fetch("https://api.example.com/v1/matches?x=1")</script>')
    s = darts.scripts_info(page)
    assert "__NEXT_DATA__" in s and "avg:1" in s and "checkout:1" in s
    assert "https://api.example.com/v1/matches?x=1" in s


@pytest.mark.parametrize("flag", ["--files", "--pages", "--web", "--bf"])
def test_dartsprobe_flags_accepted(flag):
    from unittest import mock

    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsprobe", lambda c: called.append(c)):
        m.main(["dartsprobe", flag])
    assert called


def test_mc_probe(monkeypatch):
    monkeypatch.setattr(darts.time, "sleep", lambda s: None)

    class R:
        def __init__(self, status, text):
            self.status_code, self.text = status, text

    def get(url):
        if url.endswith("robots.txt"):
            return R(200, "User-agent: *\nDisallow: /admin")
        return R(200, '<div class="match row"><span class="player">Nathan Aspinall</span>'
                      '<span class="avg" style="x">99.26</span></div>')

    out = darts.mc_probe(get)
    assert "Disallow: /admin" in out and "match×1" in out and "Nathan Aspinall" in out and "99.26" in out
    assert 'style="x"' not in out
    assert "not found" in darts.mc_probe(get, name="Nobody")


def test_mc_flag():
    from unittest import mock

    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsprobe", lambda c: called.append(c)):
        m.main(["dartsprobe", "--mc"])
    assert called


def test_mc_probe_custom_url(monkeypatch):
    monkeypatch.setattr(darts.time, "sleep", lambda s: None)
    seen = []

    class R:
        status_code, text = 200, "<div>Last 128 <span>Paul Krohne</span></div>"

    def get(url):
        seen.append(url)
        return R()

    out = darts.mc_probe(get, url="https://mastercaller.com/tournaments/x/results", name="Last 128")
    assert seen[-1] == "https://mastercaller.com/tournaments/x/results" and "Paul Krohne" in out
