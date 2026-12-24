from datetime import datetime, timedelta, timezone

from bbbot import tennisop as t

START = datetime(2026, 1, 14, 12, tzinfo=timezone.utc)


def _snap(h, p, active=True):
    return {"createdAt": (START - timedelta(hours=h)).isoformat().replace("+00:00", "Z"), "price": p, "active": active}


def _hist(book):
    return {"bookmakers": {book: {"markets": {"121": {"outcomes": {"121": {"players": {"0": [_snap(2, 2.0), _snap(20, 2.5), _snap(-1, 9.0), _snap(5, 7.0, False)]}},
                                                                 "122": {"players": {"0": [_snap(20, 1.6)]}}}}}}}}


class Fake:
    def __init__(self, cat="Challenger"):
        self.cat, self.calls = cat, []

    def get(self, path, gap=1.2, **q):
        self.calls.append((path, q))
        if path == "/account":
            return {"plan": "x", "apiKey": "SECRET", "bookmakers": ["pinnacle+30"]}
        if path == "/bookmakers":
            return [{"slug": "pinnacle+30"}, {"slug": "bet365"}, {"slug": "paddypower"}]
        if path == "/fixtures":
            fx = lambda i, a, c, s: {"fixtureId": i, "participant1Name": a, "participant2Name": "B", "categoryName": c, "tournamentName": "Oeiras", "statusName": s,  # noqa: E731
                                     "startTime": START.isoformat()}
            return [fx("1", "A", self.cat, "Finished"), fx("2", "A/C", self.cat, "Finished"), fx("3", "A", "ATP", "Finished"), fx("4", "A", self.cat, "Pre-Game")]
        if q["bookmakers"] == "pinnacle+30":
            return _hist("pinnacle+30")
        if q["bookmakers"] == "bet365":
            return _hist("bet365")
        raise RuntimeError("/historical-odds HTTP 403 RESTRICTED: Restricted bookmaker(s)")


def test_shows_who_we_can_read_and_how_early(monkeypatch):
    f = Fake()
    s = t.probe("SECRET", f)
    assert "SECRET" not in s and "ON OUR PLAN: pinnacle+30" in s and "2026-01-12 to 2026-01-18: 1 (all tennis: 4)" in s
    assert "first up 20h before at 2.50" in s and "12h 2.50" in s and "2h 2.00" in s and "last 2.00" in s and "24h" not in s.split("3. ")[1]   # in-play and suspended prices ignored
    assert "bet365: YES · first up 20h before, 2 prices" in s and "paddypower: no - " in s and "coral: not a name they use" in s and s.endswith("FINISHED")
    assert sum(p == "/fixtures" for p, _q in f.calls) == 3
    assert "levels: Chall 3, ATP 1" in t.probe("k", Fake("Chall")) and "no match to try" in t.probe("k", Fake("Chall"))
