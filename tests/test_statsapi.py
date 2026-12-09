from bbbot import statsapi as sa


class _R:
    def __init__(self, body, status=200, headers=None):
        self._b, self.status_code, self.headers, self.text = body, status, headers or {}, str(body)

    def json(self):
        return self._b


class _S:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        h = {"X-Monthly-Quota-Limit": "1000", "X-Monthly-Quota-Remaining": str(1000 - len(self.calls)),
             "X-RateLimit-Limit": "12", "X-RateLimit-Remaining": "5"}
        assert headers["Authorization"] == "Bearer k"
        if url.endswith("/football/competitions"):
            names = {"GB-ENG": ["Premier League", "Championship"], "ES": ["LaLiga"], "DE": ["Bundesliga"],
                     "IT": ["Serie A"], "FR": ["Ligue 1"]}[params["country_code"]]
            return _R({"data": [{"id": f"comp_{n[:3]}", "name": n, "xg_available": True, "has_team_stats": True,
                                 "odds_available": True} for n in names]}, headers=h)
        if url.endswith("/seasons"):
            return _R({"data": [{"id": f"s{y}", "name": f"{y}/{y + 1}", "start_year": y} for y in range(2014, 2027)]},
                      headers=h)
        if url.endswith("/football/matches"):
            return _R({"data": [{"id": "mt_1", "xg_available": True, "xg_quality": "high",
                                 "home_team": {"name": "Arsenal"}, "away_team": {"name": "Leicester"}}],
                       "meta": {"total": 380}}, headers=h)
        if url.endswith("/stats"):
            return _R({"data": {"overview": {"expected_goals": {"all": {"home": 2.3, "away": 1.1}}}},
                       "meta": {"detailed_stats": "available"}}, headers=h)
        return _R({}, 404)


def test_probe_reports_coverage_and_quota():
    s = _S()
    txt = sa.probe(sa.Client("k", session=s))
    assert "E0   Premier League" in txt and "xG=True" in txt
    assert "seasons: 13 (2014–2026)" in txt
    assert "380 finished matches" in txt and "xG {'home': 2.3, 'away': 1.1}" in txt
    assert "Quota left:" in txt and "of 1000" in txt
    assert s.calls and len(s.calls) <= 12


def test_missing_key_message(monkeypatch):
    monkeypatch.delenv("STATSAPI_KEY", raising=False)
    assert "STATSAPI_KEY missing" in sa.probe(sa.Client("", session=_S()))


def test_odds_probe_finds_corner_markets(tmp_path):
    s = _S()
    orig = s.get

    def get(url, params=None, headers=None, timeout=None):
        if url.endswith("/odds"):
            s.calls.append((url, params))
            return _R({"data": {"bookmakers": [
                {"slug": "pinnacle", "markets": {"match_corners": [{"line": 10.5, "name": "Over", "opening": None,
                                                                    "last_seen": 1.91}],
                                                 "total_goals": [{"line": 2.5, "name": "Over", "last_seen": 1.8}]}},
                {"slug": "bet365", "markets": {"match_corners": [{"line": 9.5, "name": "Under", "last_seen": 2.0}],
                                               "total_cards": [{"line": 4.5, "name": "Over", "last_seen": 1.9}]}}]}},
                      headers={"X-Monthly-Quota-Remaining": "150"})
        return orig(url, params, headers, timeout)

    s.get = get
    txt = sa.odds_probe(sa.Client("k", session=s), raw_path=str(tmp_path / "raw.json"))
    assert "match_corners    bet365, pinnacle" in txt and "total_cards      bet365" in txt
    assert "line=10.5" in txt or "line=9.5" in txt
    assert (tmp_path / "raw.json").exists()


def test_bundesliga_not_2_bundesliga():
    class C:
        calls = 0

        def get(self, path, **p):
            return {"data": [{"id": "a", "name": "2. Bundesliga"}, {"id": "b", "name": "Bundesliga"}]}
    assert sa.find_competitions(C())["D1"]["id"] == "b"
