from bbbot import dartsstat as S

LEAGUES = {"leagues": [{"leagueID": "7", "leagueName": "PDC Players Championship"},
                       {"leagueID": "11", "leagueName": "Austrian Darts Open"},
                       {"leagueID": "99", "leagueName": "Some Exhibition"}]}
SEASONS = {"league": {"leagueID": "7", "seasons": [{"seasonID": "500", "seasonName": "2024"},
                                                    {"seasonID": "600", "seasonName": "2025"}]}}
MATCH = {"matchID": "1", "matchDate": "2025-02-10", "matchStatus": {"statusID": "1"},
         "homeParticipant": {"participantName": "Luke Littler", "score": "6"},
         "awayParticipant": {"participantName": "Ryan Searle", "score": "3"},
         "score": {"sets": [{"set": 1, "legs": [{"leg": 1, "throws": [{"score": 100, "attempts": 3, "isHome": 1},
                                                                       {"score": 60, "attempts": 3, "isHome": 0}]}]}]},
         "statistic": [{"fieldName": "Average 3 darts", "homeValue": "101.2", "awayValue": "95.1"},
                       {"fieldName": "Thrown 180", "homeValue": "4", "awayValue": "2"}]}


def _getter(seen):
    def g(url, params):
        seen.append((url, params))
        if url.endswith("leagues/"):
            return LEAGUES
        if "/leagues/" in url:
            return SEASONS
        if url.endswith("matches/"):
            return {"matches": [MATCH]}
        return {"match": MATCH}
    return g


def test_probe(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET123")
    seen = []
    out = S.probe(getter=_getter(seen), sleep=lambda s: None)
    assert "leagues available: 3" in out and "PDC Players Championship" in out and "Some Exhibition" in out
    assert "2 seasons, 2024 .. 2025" in out and "matches in the season: 1" in out
    assert "Luke Littler 6-3 Ryan Searle" in out and "Average 3 darts 101.2/95.1" in out
    assert "legs 1 · visits 2 · first leg starts with home" in out
    assert "SECRET123" not in out and all(p["apikey"] == "SECRET123" for _, p in seen)


def test_no_key_and_masked_errors(monkeypatch):
    monkeypatch.delenv("STATORIUM_KEY", raising=False)
    assert "No STATORIUM_KEY" in S.probe()
    monkeypatch.setenv("STATORIUM_KEY", "SECRET123")

    def bad(url, params):
        raise OSError(f"401 for url {url}?apikey={params['apikey']}")
    out = S.probe(getter=bad, sleep=lambda s: None)
    assert "ERROR" in out and "SECRET123" not in out and "***" in out


def test_raw_shown_when_no_leagues(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET123")
    out = S.probe(getter=lambda url, params: {"error": "no access", "token": "SECRET123"}, sleep=lambda s: None)
    assert "leagues available: 0" in out and "no access" in out and "SECRET123" not in out


def test_plain_id_naming(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "K")

    def g(url, params):
        if url.endswith("leagues/"):
            return {"leagues": [{"id": 7, "name": "Players Championship", "country": {"id": 3}}]}
        if "/leagues/" in url:
            return {"seasons": [{"id": 70, "name": "2025"}]}
        if url.endswith("matches/"):
            return {"matches": [dict(MATCH, matchID=None, id=5)]}
        return {"match": dict(MATCH, id=5)}
    out = S.probe(getter=g, sleep=lambda s: None)
    assert "leagues available: 1" in out and "Players Championship" in out and "1 seasons, 2025 .. 2025" in out
    assert "Luke Littler 6-3 Ryan Searle" in out
