import importlib.util
import pathlib

import pytest

P = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "tennisdb_check.py"
spec = importlib.util.spec_from_file_location("tennisdb_check", P)
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)


class R:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.ok = body, status, status < 400

    def json(self):
        return self.body


def odds(pin=True, games=True):
    b = {"bet365": {"winner": 1.5, "loser": 2.6, "last_changed_at": "x"}}
    if pin:
        b["pinnacle"] = {"winner": 1.55, "loser": 2.65, "opened": {"winner": 1.6, "loser": 2.5}}
    t = [{"bookmaker": "bet365", "line": 22.5, "over": 1.9, "under": 1.9}]
    if pin and games:
        t.append({"bookmaker": "pinnacle", "line": 22.5, "over": 1.95, "under": 1.93})
    return {"data": {"odds": {"bookmakers": b, "markets": {"total_games": t}}}}


def server(monkeypatch, tmp_path, answer, calls=None, old=None):
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    td.save_key(str(env), "sekret")
    monkeypatch.setattr(td, "ENV", str(env))
    monkeypatch.setattr(td.time, "sleep", lambda s: None)

    def get(url, params=None, headers=None, timeout=None):
        assert headers["Authorization"] == "Bearer sekret" and "sekret" not in url
        if calls is not None:
            calls.append((url, params))
        if url.endswith("/results/yesterday"):
            return R({"data": [{"id": i} for i in range(50)]})
        if url.endswith("/matches"):
            return old or R({"data": [{"id": i} for i in range(40)]})
        if url.endswith("/meta/coverage"):
            return R({"data": {"seasons": {"2009": {"men": {"matches": 10, "with_odds": 8, "with_markets": 3},
                                                    "women": {"matches": 5, "with_odds": 4, "with_markets": 2}},
                                           "1950": {"men": {"matches": 9, "with_odds": 0, "with_markets": 0}}}}})
        return answer
    monkeypatch.setattr(td.requests, "get", get)


@pytest.mark.parametrize("o,want", [
    (odds(), "over/unders on 24"), (odds(games=False), "BUT NO OVER/UNDERS"), (odds(pin=False), "NO PINNACLE on any of 24"),
    ({"data": {"odds": {"closing": None, "bookmakers": None, "markets": None}}}, "NO PINNACLE"),
])
def test_command(monkeypatch, tmp_path, capsys, o, want):
    calls = []
    server(monkeypatch, tmp_path, R(o), calls)
    td.main([])
    s = capsys.readouterr().out
    assert want in s and "FINISHED" in s and "sekret" not in s
    assert "2009        15       12        5" in s and "1950" not in s
    assert len(calls) == 30 + 6 * 2 * 4
    assert "Old years: Pinnacle" in s and "of 36 matches" in s


def test_refused_odds_is_not_a_no(monkeypatch, tmp_path, capsys):
    server(monkeypatch, tmp_path, R({"error": {"code": "upgrade_required"}}, 403))
    td.main([])
    s = capsys.readouterr().out
    assert "COULDN'T TELL" in s and "NO PINNACLE" not in s


def test_bad_key_stops_at_once(monkeypatch, tmp_path):
    server(monkeypatch, tmp_path, None)
    monkeypatch.setattr(td.requests, "get", lambda *a, **k: R({"error": {"code": "bad_key"}}, 401))
    with pytest.raises(SystemExit, match="401 bad_key"):
        td.main([])


def test_key_saved_hidden(monkeypatch, tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("A=1\nTENNISDB_KEY=old\nB=2\n")
    monkeypatch.setattr(td, "ENV", str(env))
    monkeypatch.setattr(td.getpass, "getpass", lambda p: " newkey \n")
    td.main(["--key"])
    assert env.read_text() == "A=1\nB=2\nTENNISDB_KEY=newkey\n"
    assert "newkey" not in capsys.readouterr().out and td.read_key(str(env)) == "newkey"


def test_no_key(monkeypatch, tmp_path):
    monkeypatch.setattr(td, "ENV", str(tmp_path / "none"))
    monkeypatch.delenv("TENNISDB_KEY", raising=False)
    with pytest.raises(SystemExit, match="No key yet"):
        td.main([])


def test_old_years_shut_on_free_key(monkeypatch, tmp_path, capsys):
    calls = []
    server(monkeypatch, tmp_path, R(odds()), calls, old=R({"error": {"code": "upgrade_required"}}, 403))
    td.main([])
    s = capsys.readouterr().out
    assert "not open on this key (upgrade_required)" in s and "over/unders on 24" in s
    assert "Old years: COULDN'T TELL" in s and "FINISHED" in s and len(calls) == 31


def test_running_out_in_old_years_keeps_the_rest(monkeypatch, tmp_path, capsys):
    server(monkeypatch, tmp_path, R(odds()), old=R({"error": {"code": "quota_exceeded"}}, 429))
    td.main([])
    s = capsys.readouterr().out
    assert "stopped here" in s and "over/unders on 24" in s and "2009        15" in s and "FINISHED" in s


def test_days_are_midweek():
    for y in td.OLD_YEARS:
        d = td.july_wednesday(y)
        assert d.weekday() == 2 and d.month == 7 and 17 <= d.day <= 23
