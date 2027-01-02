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


def test_lines_says_what_there_is_without_showing_prices_or_results(tmp_path):
    import json

    from bbbot import tennis as tn
    from bbbot import tennisopdl as dl
    op = dl.connect(str(tmp_path / "tennisop.sqlite"))
    for i in range(4):
        raw = json.dumps({"fixtureId": str(i), "participant1Score": 2})
        op.execute("INSERT INTO fx VALUES (?,?,?,?,?,?)", (str(i), START.isoformat(), f"A{i}", "B", "Oeiras", raw))
        op.execute("INSERT INTO px VALUES (?,?,?,?)", (str(i), t.PIN, 3, b""))
    op.execute("INSERT INTO fx VALUES ('late','2026-10-01T10:00:00Z','Locked','B','X','{}')")
    op.execute("INSERT INTO px VALUES ('late',?,3,x'')", (t.PIN,))
    op.commit()
    db = tn.connect(str(tmp_path / "tennis.sqlite"))
    runners = json.dumps({"runners": [{"id": 1, "name": "Under"}, {"id": 2, "name": "Over"}]})
    db.execute("INSERT INTO tbf_mkt VALUES ('g','COMBINED_TOTAL','2018-01-02','','A v B','X',?,?,?,25)", (runners, '{"2|22.5": 1.9}', '{"1|22.5": 1.95, "2|22.5": 1.97}'))
    db.commit()

    class F:
        def get(self, path, gap=1.2, **q):
            if path == "/markets":
                return [{"marketId": 141, "marketName": "Total Games Over Under", "period": "result", "handicap": 22.5}, {"marketId": 121, "marketName": "Winner", "period": "result", "handicap": 0},
                        {"marketId": 12263, "marketName": "Total Games First Set", "period": "p1", "handicap": 9.5}, {"marketId": 143, "marketName": "Total Games Over Under", "period": "result", "handicap": 23.5}]
            if path == "/historical-odds":
                both = {"1": {"players": {"0": [_snap(20, 1.87), _snap(3, 1.93), _snap(-1, 7.77)]}}, "2": {"players": {"0": [_snap(18, 1.95)]}}}
                one = {"1": both["1"]}
                return {"bookmakers": {"pinnacle": {"markets": {"141": {"outcomes": both}, "143": {"outcomes": one}, "12263": {"outcomes": both}}}}} if q["fixtureId"] != "3" else {}
            if path == "/scores":
                return {"fixtureId": "1", "scores": {"p1": 7}}
            raise RuntimeError("/settlements HTTP 403 no")
    s = t.lines("SECRET", tmp_path, F())
    assert "lists 2 total games lines (22.5 to 23.5)" in s and "A0 v B: 1 lines with both sides, first up 18h before, 3 prices" in s and "A3 v B: no games lines" in s, s
    assert "3 of 4 matches" in s and "Locked" not in s and "1.87" not in s and "participant1Score" in s and "/scores: answers, with fixtureId, scores" in s and "/settlements: no" in s
    assert "1 games markets" in s and "2 hours before 0, at the start 1" in s and "20+ trades before the start 1" in s and "SECRET" not in s and s.endswith("FINISHED")
