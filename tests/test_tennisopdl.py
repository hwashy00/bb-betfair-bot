import json
import zlib
from datetime import date

from bbbot import tennisopdl as d


class Fake:
    def __init__(self, fail=()):
        self.fail, self.lists, self.hist = set(fail), 0, []

    def get(self, path, gap=1.2, **q):
        if path == "/fixtures":
            self.lists += 1
            a = q["from"]
            fx = lambda i, cat="Challenger", n="B", st="Finished": {"fixtureId": f"{a}-{i}", "participant1Name": "A", "participant2Name": n, "categoryName": cat,  # noqa: E731
                                                                     "tournamentName": "Oeiras", "statusName": st, "startTime": f"{a}T12:00:00Z"}
            return [fx(1), fx(2), fx(3, "ATP"), fx(4, n="B/C"), fx(5, st="Cancelled")]
        self.hist.append(q["fixtureId"])
        if q["fixtureId"] in self.fail:
            raise RuntimeError("/historical-odds HTTP 500 x")
        if "403" in self.fail:
            raise RuntimeError("/historical-odds HTTP 403 RESTRICTED")
        if q["fixtureId"].endswith("-2"):
            return []
        s = [{"createdAt": "2026-01-01T09:00:00Z", "price": 2.1}, {"createdAt": "2026-01-01T03:00:00Z", "price": 2.4, "active": False, "limit": 5}]
        return {"bookmakers": {"pinnacle": {"markets": {"121": {"outcomes": {"121": {"players": {"0": s}}}}, "999": {"outcomes": {}}}}}}


def test_resumes_keeps_failures_for_next_time_and_shows_no_prices(tmp_path, capsys):
    today, naps = date(2026, 1, 22), []
    f = Fake(fail={"2026-01-10-1"})
    t = d.run("SECRET", tmp_path, c=f, today=today, sleep=naps.append)
    assert f.lists == 3 and len(f.hist) == 6 and naps == [30]
    assert t == "FINISHED: 5 matches, 2 with Pinnacle prices · 1 failed, run it again to pick them up"
    said = capsys.readouterr().out + t
    assert "2.1" not in said and "2.4" not in said and "SECRET" not in said
    g = Fake()
    assert d.run("k", tmp_path, c=g, today=today) == "FINISHED: 6 matches, 3 with Pinnacle prices"
    assert g.hist == ["2026-01-10-1"] and g.lists == 1      # only the latest dates are listed again
    db = d.connect(str(tmp_path / "tennisop.sqlite"))
    px = json.loads(zlib.decompress(db.execute("SELECT px FROM px WHERE fid='2026-01-01-1'").fetchone()[0]))
    assert px == {"121": [["2026-01-01T03:00:00Z", 2.4, False], ["2026-01-01T09:00:00Z", 2.1, True]]}


def test_stops_when_refused(tmp_path):
    f = Fake(fail={"403"})
    assert d.run("k", tmp_path, c=f, today=date(2026, 1, 20)).startswith("STOPPED after 0 matches") and len(f.hist) == 1


def test_every_market_is_kept_before_the_start_only_and_apart_from_the_old_table(tmp_path, capsys):
    class All(Fake):
        def get(self, path, gap=1.2, **q):
            if path == "/markets":
                return [{"marketId": 141, "marketName": "Total Games Over Under", "period": "result", "handicap": 22.5, "outcomes": [{"outcomeId": 141, "outcomeName": "Over"}]},
                        {"marketId": 121, "marketName": "Winner", "period": "result", "handicap": 0}]
            if path == "/fixtures":
                return super().get(path, gap, **q)
            self.hist.append(q["fixtureId"])
            if q["fixtureId"].endswith("-2"):
                return []
            day = q["fixtureId"][:10]
            s = [{"createdAt": f"{day}T13:00:00Z", "price": 7.7}, {"createdAt": f"{day}T09:00:00Z", "price": 1.9}]
            side = {"players": {"0": s}}
            return {"bookmakers": {"pinnacle": {"markets": {"141": {"outcomes": {"141": side, "142": side}}, "121": {"outcomes": {"121": side}}, "999": {"outcomes": {}}}}}}
    today = date(2026, 1, 12)
    f = All()
    t = d.run("SECRET", tmp_path, c=f, today=today, every=True)
    assert t == "FINISHED: 4 matches, 2 with over/under games lines" and "1.9" not in capsys.readouterr().out
    db = d.connect(str(tmp_path / "tennisop.sqlite"))
    px = json.loads(zlib.decompress(db.execute("SELECT px FROM pxall WHERE fid='2026-01-01-1'").fetchone()[0]))
    one = [["2026-01-01T09:00:00Z", 1.9, True]]
    assert px == {"141": {"141": one, "142": one}, "121": {"121": one}}        # the 1pm price came after the start
    assert db.execute("SELECT COUNT(*) FROM px").fetchone()[0] == 0 and "Over" in db.execute("SELECT raw FROM mkts WHERE id='141'").fetchone()[0]
    g = All()
    assert d.run("k", tmp_path, c=g, today=today, every=True).startswith("FINISHED: 4") and g.hist == []     # stop and start: nothing twice
