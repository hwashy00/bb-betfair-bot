from bbbot import apifootball as af


class FakeApi:
    used = 0

    def get(self, path, **p):
        self.used += 1
        if path == "status":
            return {"response": {"subscription": {"plan": "Free", "active": True, "end": "2027-01-20"},
                                 "requests": {"current": 3, "limit_day": 100}}}
        if path == "leagues":
            return {"response": [{"seasons": [
                {"year": 2015, "coverage": {"fixtures": {"statistics_fixtures": False, "statistics_players": False}}},
                {"year": 2019, "coverage": {"fixtures": {"statistics_fixtures": True, "statistics_players": True}}}]}]}
        if path == "fixtures":
            if p["season"] == 2016:
                return {"errors": {"plan": "Free plans do not have access to this season, try from 2022 to 2024."}}
            return {"response": [{"fixture": {"id": 7, "date": "2019-10-05T14:00", "status": {"short": "FT"}},
                                  "teams": {"home": {"name": "Arsenal"}, "away": {"name": "Leeds"}}}]}
        if path == "fixtures/players":
            mk = lambda n, m, t, o: {"player": {"name": n}, "statistics": [  # noqa: E731
                {"games": {"minutes": m}, "shots": {"total": t, "on": o}}]}
            return {"response": [{"players": [mk("Saka", 90, 4, 2), mk("Odegaard", 85, None, None),
                                              mk("Sub", None, None, None)]}]}
        return {}


def test_probe_reads_plan_coverage_and_shots():
    txt = af.probe(FakeApi(), seasons=(2016, 2019))
    assert "plan: Free" in txt and "requests today 3/100" in txt
    assert "2015: -/-" in txt and "2019: Y/Y" in txt
    assert "2016: plan: Free plans do not have access" in txt
    assert "Arsenal v Leeds" in txt and "2 played · 1 had a shot · 2 on target" in txt and "Saka 4/2" in txt


def test_missing_key(monkeypatch):
    monkeypatch.delenv("APIFOOTBALL_KEY", raising=False)
    try:
        af.ApiFootball("")
    except RuntimeError as e:
        assert "APIFOOTBALL_KEY" in str(e)


class FakePro(FakeApi):
    def __init__(self, limit=100, current=0):
        self.limit, self.current, self.used, self.pause = limit, current, 0, 0

    def get(self, path, **p):
        self.used += 1
        if path == "status":
            return {"response": {"subscription": {"plan": "Pro"}, "requests": {"current": self.current,
                                                                               "limit_day": self.limit}}}
        if path == "fixtures":
            y = p["season"]
            return {"response": [
                {"fixture": {"id": y * 10 + i, "date": f"{y}-09-0{i}T15:00:00+00:00", "status": {"short": "FT"},
                             "referee": "M. Dean"}, "league": {"season": y},
                 "teams": {"home": {"id": 1, "name": "Arsenal"}, "away": {"id": 2, "name": "Leeds"}},
                 "goals": {"home": 2, "away": 1}} for i in range(1, 4)] + [
                {"fixture": {"id": y * 10 + 9, "date": f"{y}-12-01T15:00", "status": {"short": "NS"}},
                 "league": {"season": y}, "teams": {"home": {"id": 2, "name": "Leeds"}, "away": {"id": 1, "name": "Arsenal"}},
                 "goals": {"home": None, "away": None}}]}
        if path == "fixtures/players":
            return {"response": [{"team": {"id": 1, "name": "Arsenal"}, "players": [
                {"player": {"id": 7, "name": "Saka"}, "statistics": [
                    {"games": {"minutes": 90, "position": "F", "substitute": False}, "shots": {"total": 4, "on": 2},
                     "fouls": {"committed": None, "drawn": 3}, "cards": {"yellow": 1, "red": 0},
                     "goals": {"total": 1, "assists": None}}]},
                {"player": {"id": 8, "name": "Unused"}, "statistics": [{"games": {"minutes": None}}]}]}]}
        return {}


def test_download_stores_and_resumes(tmp_path):
    from bbbot import football as fb
    db = fb.connect(str(tmp_path / "f.sqlite"))
    out = af.download(db, FakePro(), first=2023, last=2024, say=lambda *a: None)
    assert "6 matches fetched now · 6 matches stored · 6 player-match rows" in out
    r = db.execute("SELECT player, position, sub, minutes, shots, sot, fouls_c, fouls_d, yellow, goals, assists "
                   "FROM af_pl LIMIT 1").fetchone()
    assert r == ("Saka", "F", 0, 90, 4, 2, 0, 3, 1, 1, 0)
    assert db.execute("SELECT COUNT(*) FROM af_fix").fetchone()[0] == 8  # incl. not-started fixtures
    assert "0 matches fetched now" in af.download(db, FakePro(), first=2023, last=2024, say=lambda *a: None)


def test_download_stops_before_the_limit(tmp_path):
    from bbbot import football as fb
    db = fb.connect(str(tmp_path / "f.sqlite"))
    msgs = []
    af.download(db, FakePro(limit=100, current=76), first=2023, last=2024, say=msgs.append, keep_spare=20)
    assert db.execute("SELECT COUNT(*) FROM af_done").fetchone()[0] == 3  # 24 left: fixtures 2023 + 3 matches = 20
    assert any("run again tomorrow" in m for m in msgs) or db.execute("SELECT COUNT(*) FROM af_fix").fetchone()[0] == 4
