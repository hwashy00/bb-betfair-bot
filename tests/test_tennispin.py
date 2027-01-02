import fcntl
import sys
import threading
import time
from datetime import date
from types import SimpleNamespace

from bbbot import tennisopdl as d
from bbbot import tennispin as t


class Fake:
    def __init__(self, stop=None):
        self.hist, self.lists, self.stop = [], 0, stop

    def get(self, path, gap=1.2, **q):
        if path == "/markets":
            return [dict(marketId=121, marketName="Winner", period="result"), dict(marketId=141, marketName="Total Games Over Under", period="result", handicap=22.5), dict(marketId=150, marketName="Games Handicap", period="result", handicap=-1.5),
                    dict(marketId=160, marketName="Winner", period="p1")]
        if path == "/fixtures":
            self.lists += 1
            a = q["from"]
            fx = lambda i, cat, n="B", st="Finished", **k: dict(fixtureId=f"{a}-{i}", participant1Name="A", participant2Name=n, categoryName=cat, tournamentName="Auckland", statusName=st, startTime=f"{a}T12:00:00Z", **k)  # noqa: E731
            return [fx(1, "ATP", trueStartTime=f"{a}T11:00:00Z"), fx(2, "ITF Women"), fx(3, "Challenger"), fx(4, "WTA 125K"), fx(5, "ATP", "B/C"), fx(6, "WTA", st="Cancelled"), fx(7, "Simulated Reality"), fx(8, "WTA", trueStartTime=f"{a}T15:00:00Z")]
        self.hist.append(q["fixtureId"])
        if self.stop and len(self.hist) > self.stop:
            raise RuntimeError("/historical-odds HTTP 403 x")
        day = q["fixtureId"][:10]
        s = [dict(createdAt=f"{day}T{h:02d}:30:00Z", price=p, active=on) for h, p, on in ((3, 2.4, True), (9, 2.1, True), (10, 9.9, False), (11, 3.3, True), (14, 4.4, True))]
        side = dict(players={"0": s})
        return dict(bookmakers=dict(pinnacle=dict(markets={k: dict(outcomes={k: side, k + "x": side}) for k in ("121", "141", "160")})))


def test_everything_in_order_and_the_close_is_the_close(tmp_path, capsys):
    f, today = Fake(), date(2026, 1, 12)
    out = t.run("SECRET", tmp_path, c=f, today=today, sleep=lambda _s: None)
    assert [h[-1] for h in f.hist] == ["1", "8", "1", "8", "4", "4", "2", "2", "3", "3"] and f.lists == 2 and out.endswith("FINISHED")      # tour, 125, ITF, Challenger, newest first
    assert "main tour: 4 finished matches · 4 looked up · closing price for match winner 4 · over/under games 4 · games handicap 0" in out and "ITF: 2" in out and "winner, p1 20" not in out and "also kept: winner, p1" in out
    said = out + capsys.readouterr().out
    assert not any(p in said for p in ("2.4", "2.1", "9.9", "3.3", "4.4", "SECRET")) and "left out: Simulated Reality 2, ATP 2" in said or "ATP 2" in said
    db = d.connect(str(tmp_path / "tennisop.sqlite"))
    c = lambda i: db.execute("SELECT first, close, close_at, moves FROM pinclose WHERE fid = ? AND market = '121' AND side = '121'", (f"2026-01-01-{i}",)).fetchone()  # noqa: E731
    assert c(1) == (2.4, 2.1, "2026-01-01T09:30:00Z", 2)               # really off at 11, an hour early: the 11:30 price is in play, the suspended one doesn't count
    assert c(2) == (2.4, 3.3, "2026-01-01T11:30:00Z", 3) and c(8) == (2.4, 4.4, "2026-01-01T14:30:00Z", 4)      # noon as listed; three hours late
    assert db.execute("SELECT COUNT(*) FROM fx").fetchone()[0] == 0    # the Challenger list isn't touched
    g = Fake()
    assert t.run("k", tmp_path, c=g, today=today, sleep=lambda _s: None) == out and g.hist == []


def test_closes_the_challenger_downloads_too(tmp_path):
    f, today = Fake(), date(2026, 1, 12)
    d.run("k", tmp_path, c=f, today=today, every=True, sleep=lambda _s: None)
    assert len(f.hist) == 2
    out = t.run("k", tmp_path, download=False)
    assert "Challenger: 2 finished matches · 2 looked up · closing price for match winner 2" in out and out.endswith("FINISHED")
    g = Fake()
    t.run("k", tmp_path, c=g, today=today, sleep=lambda _s: None)
    assert len(g.hist) == 8 and not any(h.endswith("-3") for h in g.hist)


def test_stops_when_refused_and_carries_on(tmp_path):
    out = t.run("k", tmp_path, c=Fake(stop=3), today=date(2026, 1, 12), sleep=lambda _s: None)
    assert "STOPPED after 3 matches" in out and "main tour: 4 finished matches · 3 looked up" in out
    g = Fake()
    t.run("k", tmp_path, c=g, today=date(2026, 1, 12), sleep=lambda _s: None)
    assert len(g.hist) == 7


def test_waits_its_turn(tmp_path, capsys):
    lock, f, got = open(tmp_path / "tennisop.sqlite-lock", "w"), Fake(), []
    fcntl.flock(lock, fcntl.LOCK_EX)
    th = threading.Thread(target=lambda: got.append(t.run("k", tmp_path, c=f, today=date(2026, 1, 5), sleep=lambda _s: None)))
    th.start()
    time.sleep(0.5)
    assert f.lists == 0 and not got
    fcntl.flock(lock, fcntl.LOCK_UN)
    th.join(20)
    assert got[0].endswith("FINISHED") and "waiting for it to finish" in capsys.readouterr().out


def test_the_command(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    monkeypatch.setattr(sys, "argv", ["bbbot", "tennisop", "--closing", "--count"])
    m.cmd_tennisop(SimpleNamespace(oddspapi_key="k", db_path=str(tmp_path / "bbbot.sqlite")))
    assert "PINNACLE'S CLOSING LINES" in capsys.readouterr().out
