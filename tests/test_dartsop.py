from unittest import mock

from bbbot import dartsop as O


class R:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, ""

    def json(self):
        return self._d


def test_probe_reads_fixtures_and_history():
    fx = [{"fixtureId": "id1", "tournamentName": "Players Championship 29", "statusName": "Finished",
           "participant1Name": "Chris Dobey", "participant2Name": "Mickey Mansell", "hasOdds": True,
           "startTime": "2026-10-29T12:00:00Z"},
          {"fixtureId": "id2", "tournamentName": "Modus Super Series", "statusName": "Finished", "hasOdds": True}]
    hist = {"bookmakers": {"bet365": {"markets": {"191": {"outcomes": {
        "191": {"players": {"0": [{"price": 1.5, "createdAt": "2026-10-28T09:00"},
                                  {"price": 1.4, "createdAt": "2026-10-29T11:59"}]}}}}}}}}
    seen = []

    def get(url, params=None, timeout=None):
        seen.append((url, dict(params)))
        if url.endswith("/account"):
            return R(200, {"plan": "free", "requestLimit": 250})
        if url.endswith("/fixtures"):
            return R(200, fx)
        return R(200, hist)

    with mock.patch("requests.Session.get", side_effect=get), mock.patch("time.sleep"):
        out = O.probe("SECRET", windows=[(O.date(2026, 10, 21), O.date(2026, 10, 30))])
    assert "Players Championship fixtures found: 1" in out
    assert "Chris Dobey v Mickey Mansell" in out and "first 1.5" in out and "last 1.4" in out
    assert "SECRET" not in out and all(p.get("apiKey") == "SECRET" for _, p in seen)


def test_errors_never_show_key():
    with mock.patch("requests.Session.get", return_value=R(401, {"error": {"code": "AUTH", "message": "bad"}})):
        try:
            O.Client("SECRET").get("/account")
        except RuntimeError as e:
            assert "SECRET" not in str(e) and "401" in str(e)
