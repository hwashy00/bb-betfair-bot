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
