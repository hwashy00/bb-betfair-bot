import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from bbbot import dartslive as L
from bbbot import dartsmoney as M

T = datetime(2027, 1, 4, 10, 0, tzinfo=timezone.utc)
MS = [dict(market_id=f"1.{k}", event="Neil Duff v Steve West", event_id="1", competition=c, start=T + timedelta(minutes=30), runners=[(1, "Neil Duff"), (2, "Steve West")]) for k, c in ((1, "MODUS Super Series"), (2, "PDC Masters"))]


def _book(inplay=False, size=35.0, status="OPEN", matched=120.0):
    return dict(status=status, inplay=inplay, matched=matched, runners={1: dict(back=1.8, back_size=size, lay=1.9, lay_size=12.0), 2: dict(back=2.1, back_size=size, lay=None, lay_size=0.0)})


def test_reads_betfairs_answer():
    px = lambda p, s: NS(price=p, size=s)  # noqa: E731
    b = NS(market_id="1.1", status="OPEN", inplay=False, total_matched=88.5, runners=[NS(selection_id=1, ex=NS(available_to_back=[px(1.8, 35)], available_to_lay=[])), NS(selection_id=2, ex=None)])
    bf = NS(filters=NS(price_projection=lambda **k: k, price_data=lambda **k: k), client=NS(betting=NS(list_market_book=lambda **k: [b])))
    assert M.books(bf, ["1.1"]) == {"1.1": dict(status="OPEN", inplay=False, matched=88.5, runners={1: dict(back=1.8, back_size=35.0, lay=None, lay_size=0.0), 2: dict(back=None, back_size=0.0, lay=None, lay_size=0.0)})}


def test_now():
    t = M.now_(None, lambda _t: MS, lambda ids: {i: _book() for i in ids}, T)
    assert "MODUS SUPER SERIES: 1 matches · middle match has £120 matched" in t and "Neil Duff: 1.8 (£35) / 1.9 (£12)" in t and "Steve West: 2.1 (£35) / nothing" in t
    assert "No darts matches" in M.now_(None, lambda _t: [], None, T) and "doesn't show amounts" in M.now_(None, lambda _t: MS, lambda ids: {i: _book(matched=0) for i in ids}, T)


def test_writes_down_until_the_off_then_adds_up():
    db, state = sqlite3.connect(":memory:"), {}
    w = M.Watch(None, db, lambda _t: MS, lambda ids: {i: state[i] for i in ids})
    assert "Nothing written down yet" in M.report(db)
    for k in range(10):
        state.update({"1.1": _book(size=5.0 + k * 10), "1.2": _book(size=500.0)})
        w.step(T + timedelta(minutes=2 * k))
    state["1.1"] = _book(inplay=True)
    w.step(T + timedelta(minutes=20))
    n = db.execute("SELECT COUNT(*) FROM dm_money WHERE market_id = '1.1'").fetchone()[0]
    w.step(T + timedelta(minutes=22))
    assert n == 22 == db.execute("SELECT COUNT(*) FROM dm_money WHERE market_id = '1.1'").fetchone()[0]
    t = M.report(db)
    assert "last reading before the off, 1 matches: £95 there to back" in t and "10 minutes before, 1 matches: £55 there to back" in t and "PDC" not in t and "100% of players had £20 or more" in t, t


def test_a_failure_doesnt_stop_the_paper_bot(monkeypatch):
    done = []
    live = L.Live(NS(keep_alive=lambda: None), sqlite3.connect(":memory:"), None, L.Model({}, set()), markets_fn=lambda _n: [], money=NS(step=lambda _t: 1 / 0))
    monkeypatch.setattr(live, "step", lambda _t: done.append(1))

    def nap(_s):
        raise KeyboardInterrupt
    monkeypatch.setattr(L.time, "sleep", nap)
    try:
        live.run(stop_hour_utc=25)
    except KeyboardInterrupt:
        pass
    assert done == [1]


def test_the_commands(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    monkeypatch.setattr(m, "_bf", lambda _c: None)
    monkeypatch.setattr(M, "fetch_markets", lambda *_a: MS)
    monkeypatch.setattr(M, "books", lambda _bf, ids: {i: _book() for i in ids})
    for flag, want in (("--now", "DARTS ON BETFAIR NOW"), ("--money", "Nothing written down yet")):
        monkeypatch.setattr(sys, "argv", ["bbbot", "dartsmodus", flag])
        m.cmd_dartsmodus(NS(db_path=str(tmp_path / "bbbot.sqlite")))
        t = capsys.readouterr().out
        assert want in t and t.rstrip().endswith("FINISHED")
