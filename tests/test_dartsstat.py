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


FULL = {"matchID": "104326", "matchDate": "2025-11-27",
        "homeParticipant": {"participantName": "Tom Bissell", "score": "5"},
        "awayParticipant": {"participantName": "Rob Owen", "score": "6"},
        "statistic": [{"fieldName": "Average 3 darts", "homeValue": "90.29", "awayValue": "90.50"},
                      {"fieldName": "Thrown 180", "homeValue": "4", "awayValue": "0"},
                      {"fieldName": "Checkouts accuracy", "homeValue": "71.00", "awayValue": "50.00"}],
        "score": {"sets": [{"set": 1, "legs": [
            {"leg": 1, "throws": [{"score": 100, "attempts": 3, "isHome": 0}, {"score": 140, "attempts": 3, "isHome": 1},
                                  {"score": 60, "attempts": 3, "isHome": 0}, {"score": 100, "attempts": 3, "isHome": 1},
                                  {"score": 81, "attempts": 3, "isHome": 0}, {"score": 180, "attempts": 3, "isHome": 1},
                                  {"score": 81, "attempts": 2, "isHome": 1}]}]}]}}


def test_parse_match():
    row, legs = S.parse_match(FULL)
    assert row["avg_h"] == 90.29 and row["s180_h"] == 4 and row["coacc_a"] == 50.0 and row["score_a"] == 6
    assert row["legs"] == 1 and row["visits"] == 7
    (mid, st, lg, starter, winner, dh, da, f9h, f9a, sh, sa), = legs
    assert starter == 0 and winner == 1 and dh == 11 and da == 9 and f9h == 420 and f9a == 241 and sh == 501


def test_download_resumable(monkeypatch):
    import sqlite3
    monkeypatch.setenv("STATORIUM_KEY", "K")
    calls = []

    def g(url, params):
        calls.append(url)
        if url.endswith("leagues/"):
            return {"leagues": [{"id": 35, "name": "Players Championships"}, {"id": 99, "name": "PDC Women's Series"}]}
        if "/leagues/" in url:
            return {"seasons": [{"id": 1, "name": "2018 PC 01"}, {"id": 2, "name": "2025 PC 30 Wigan"}]}
        if url.endswith("matches/"):
            return {"matches": [dict(FULL, statistic=None, score=None),
                                {"matchID": "9", "matchDate": "2099-01-01", "homeParticipant": {"participantName": "A"},
                                 "awayParticipant": {"participantName": "B"}}]}
        return {"match": FULL}
    db = sqlite3.connect(":memory:")
    st = S.download(db, getter=g, sleep=lambda s: None)
    assert st["matches"] == 1 and st["seasons"] == 1 and not st["errors"]
    assert not any("leagues/99/" in c for c in calls)          # women's series skipped
    assert db.execute("SELECT avg_h, legs FROM st_match").fetchone() == (90.29, 1)
    assert db.execute("SELECT COUNT(*) FROM st_leg").fetchone()[0] == 1
    calls.clear()
    st = S.download(db, getter=g, sleep=lambda s: None)
    assert st["matches"] == 0 and st["skipped_known"] == 1 and not any(c.endswith("104326/") for c in calls)
    assert "Players Championships" in S.summary(db)


def test_year_from_season_name():
    assert S._year("2025 PC 30 Wigan") == 2025 and S._year("UK Open 2019") == 2019
    assert S._year("2019/2020") == 2019 and S._year("Season one") is None and S._year("PC 12345") is None


def test_download_year_range(monkeypatch):
    import sqlite3
    monkeypatch.setenv("STATORIUM_KEY", "K")
    lists = []

    def g(url, params):
        if url.endswith("leagues/"):
            return {"leagues": [{"id": 35, "name": "Players Championships"}]}
        if "/leagues/" in url:
            return {"seasons": [{"id": 1, "name": "2012 PC 01"}, {"id": 2, "name": "2018 PC 03"},
                                {"id": 3, "name": "2025 PC 30 Wigan"}]}
        if url.endswith("matches/"):
            lists.append(params.get("season_id"))
            return {"matches": []}
        return {"match": FULL}
    st = S.download(sqlite3.connect(":memory:"), getter=g, sleep=lambda s: None, first_year=2012, last_year=2018)
    assert st["seasons"] == 2 and 3 not in lists and set(lists) == {1, 2}


def test_cli_accepts_year_range():
    import sys
    from unittest import mock
    import bbbot.__main__ as m
    got = {}
    with mock.patch.object(m, "Config"), mock.patch("bbbot.darts.connect"), mock.patch("bbbot.darts.db_file"), \
            mock.patch("bbbot.dartsstat.download", lambda db, **kw: got.update(kw) or
                       {"seasons": 0, "matches": 0, "skipped_known": 0, "errors": []}), \
            mock.patch("bbbot.dartsstat.summary", lambda db: ""), \
            mock.patch.object(sys, "argv", ["x", "dartsstat", "--download", "--first=2012", "--last=2018"]):
        m.main(["dartsstat", "--download", "--first=2012", "--last=2018"])
    assert got == {"first_year": 2012, "last_year": 2018}
