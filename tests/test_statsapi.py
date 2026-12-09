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
