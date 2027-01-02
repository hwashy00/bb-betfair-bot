import sys
from datetime import date, timedelta

import pytest

from bbbot import tennis, tennisold as t

TODAY = date(2027, 1, 2)


def setup_db(base, skip_ch=False):
    db = tennis.connect(str(base / "tennis.sqlite"))
    for y in range(2013, 2027):
        for d in t.wednesdays(y):
            for i in range(20):
                db.execute("INSERT INTO todds (tour, mdate, winner, loser, psw, psl) VALUES ('atp',?,?,?,1.5,2.7)", (d.isoformat(), f"Win{chr(97 + i)} A.", f"Lose{chr(97 + i)} B."))
                db.execute("INSERT INTO tbf (market_id, day, p1, p2, pre1, pre2) VALUES (?,?,?,?,2.7,1.5)", (f"{d}{i}", (d + timedelta(days=1)).isoformat(), f"Bob Chlose{chr(97 + i)}", f"Al Chwin{chr(97 + i)}"))
    db.commit()


class R:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.ok, self.text = body, status, status < 400, str(body)

    def json(self):
        return self.body


def server(monkeypatch, last=(1.5, 2.7), first=(1.8, 2.1), ou=22.5, odds=None, flip=False, calls=None):
    def get(url, params=None, headers=None, timeout=None):
        assert headers == {"X-Gravitee-Api-Key": "sekret"} and "sekret" not in url + str(params)
        if calls is not None:
            calls.append((url, params))
        if "/results/" in url:
            assert params["filter"] == "PlayerGroup:singles"
            if "/wta/" in url:
                return R({"data": [], "hasNextPage": False})
            m = lambda i, rk, w, lo, **k: dict(matchKey=f"{rk}-{i}", date="x", player1=dict(name=w), player2=dict(name=lo), tournament=dict(rankId=rk), oddsAvailable=True, **k)  # noqa: E731
            L = [chr(97 + i) for i in range(20)]
            if params["pageNo"] == 1:
                return R({"data": [m(i, 2, f"Abe Win{x}", f"Ben Lose{x}") for i, x in enumerate(L)] + [m(99, 2, "A/B", "C/D"), m(98, 5, "Team One", "Team Two")], "hasNextPage": True})
            return R({"data": [m(i, "1", f"Al Chwin{x}", f"Bob Chlose{x}") for i, x in enumerate(L)], "hasNextPage": False})
        if odds is not None:
            return odds
        assert params["match_key"] and params["year"] >= 2010
        o = (lambda p, at, **k: dict(od1=str(p[flip]), od2=str(p[not flip]), addTime=at, **k))
        res = {"Full Time Result": {"Pinnacle": [o(last, 200), o(first, 100)], "Marathonbet": [o((9, 9), 300)]}}
        if ou:
            res["Over Under"] = {"Pinnacle": [o((1.9, 1.95), 100, line=str(ou))]}
        return R({"success": True, "result": res})
    monkeypatch.setattr(t.requests, "get", get)
    monkeypatch.setattr(t.Client.__init__, "__defaults__", (0, lambda s: None))      # no waiting between calls


def go(tmp_path):
    return t.run(tmp_path, c=t.Client("sekret", sleep=lambda s: None), today=TODAY)


def test_closing_price_found(monkeypatch, tmp_path):
    setup_db(tmp_path)
    calls = []
    server(monkeypatch, calls=calls)
    out = go(tmp_path)
    assert "156 matches" in out                       # 12 a year, 2013-25: 2026 is never compared
    assert "last price is the same: 100%" in out and "first price is the same: 0%" in out and "YES, IT'S THE CLOSING PRICE" in out and "other way round: 0" in out
    assert "80 matches" in out and "typical gap 0.0 points" in out and "FITS" in out      # Challengers 8 a year, 2016-25
    assert "2010-12      120    100% |     36   100% 100%      2" in out and "2026-27" in out
    assert not any(p in out for p in ("1.5 ", "2.7", "1.8", "2.1", "sekret")) and out.endswith("FINISHED")
    assert len(calls) < 1000


def test_players_the_other_way_round(monkeypatch, tmp_path):
    setup_db(tmp_path)
    server(monkeypatch, flip=True)
    out = go(tmp_path)
    assert "other way round: 156" in out and "YES, IT'S" in out and "typical gap 0.0" in out


def test_not_the_closing_price_and_no_over_unders(monkeypatch, tmp_path):
    setup_db(tmp_path)
    server(monkeypatch, last=(1.05, 15.0), first=(1.5, 2.7), ou=None)
    out = go(tmp_path)
    assert "NOT SHOWN" in out and "first price is the same: 100%" in out and "miles off (10+ points, so maybe in play): 100%" in out and "DOESN'T FIT" in out and "100%   0%" in out


def test_sets_line_isnt_games(monkeypatch, tmp_path):
    setup_db(tmp_path)
    server(monkeypatch, ou=2.5)
    assert "100%   0%" in go(tmp_path)


def test_nothing_held_says_too_few(monkeypatch, tmp_path):
    server(monkeypatch)
    assert "TOO FEW TO SAY" in go(tmp_path)


@pytest.mark.parametrize("body", [{"success": True, "result": {}}, {"success": True, "result": []}, {"success": False}])
def test_empty_answers(monkeypatch, tmp_path, body):
    server(monkeypatch, odds=R(body))
    out = go(tmp_path)
    assert "markets seen: none" in out and "fields on a match: " in out and out.endswith("FINISHED")


def test_refused_lookups_stop_early(monkeypatch, tmp_path):
    calls = []
    server(monkeypatch, odds=R({"message": "not in plan"}, 403), calls=calls)
    out = go(tmp_path)
    assert "STOPPED: every price lookup is refused: HTTP 403" in out and "not in plan" in out and len(calls) < 30


def test_the_command_itself(monkeypatch, tmp_path, capsys):
    from bbbot.__main__ import main
    setup_db(tmp_path)
    server(monkeypatch)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "bbbot.sqlite"))
    monkeypatch.delenv("SPORTSAPI365_KEY", raising=False)
    monkeypatch.setenv("TENNISDB_KEY", "sekret")
    monkeypatch.setattr(sys, "argv", ["bbbot", "tennisop", "--old"])
    main()
    out = capsys.readouterr().out
    assert "YES, IT'S THE CLOSING PRICE" in out and "FINISHED" in out and "sekret" not in out
