import sqlite3
from datetime import datetime, timezone
from unittest import mock

from bbbot import dartslive as L

NOW = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)


class Note:
    def __init__(self):
        self.sent = []

    def send(self, t):
        self.sent.append(t)


def _model():
    st = {"anna smith": {"fin": 0.15, "trend": 3.0, "n": 50}, "bob jones": {"fin": -0.10, "trend": -2.0, "n": 50},
          "new guy": {"fin": 0.0, "trend": 0.0, "n": 3}}
    return L.Model(st, set(st), weights=(1.0, 1.5, 0.02))


MARKETS = [{"market_id": "1.1", "event": "Anna Smith v Bob Jones", "start": NOW,
            "runners": [(11, "Anna Smith"), (22, "Bob Jones")]},
           {"market_id": "1.2", "event": "Anna Smith v New Guy", "start": NOW,
            "runners": [(11, "Anna Smith"), (33, "New Guy")]},
           {"market_id": "1.3", "event": "A v B - test", "start": NOW, "runners": [(1, "A"), (2, "B")]}]


def _book(status="OPEN", inplay=False, a=(2.2, 40.0, 2.1), b=(1.8, 60.0, 1.9), res=("ACTIVE", "ACTIVE")):
    return {"status": status, "inplay": inplay,
            "runners": {11: {"status": res[0], "back": a[0], "size": a[1], "ltp": a[2]},
                        22: {"status": res[1], "back": b[0], "size": b[1], "ltp": b[2]},
                        33: {"status": "ACTIVE", "back": 9.0, "size": 5.0, "ltp": 9.0}}}


def test_model_chance_moves_towards_better_finisher_and_form():
    m = _model()
    a, b = m.player("Anna Smith"), m.player("Bob Jones")
    assert m.player("New Guy") is None  # too few matches to trust
    c = m.chance(2.1, 1.9, a, b)
    assert c > (1 / 2.1) / (1 / 2.1 + 1 / 1.9) + 0.05


def test_step_alerts_once_updates_pre_prices_and_settles():
    db = sqlite3.connect(":memory:")
    note = Note()
    books = {"1.1": _book(), "1.2": _book()}
    live = L.Live(None, db, note, _model(), markets_fn=lambda now: MARKETS, books_fn=lambda ids: {i: books[i] for i in ids if i in books})
    assert live.step(NOW) == 1                       # Anna big enough; Bob not; New Guy unrated; test market ignored
    row = db.execute("SELECT name, back, back_size, telegram, edge FROM dl_alert").fetchone()
    assert row[0] == "Anna Smith" and row[1] == 2.2 and row[2] == 40.0 and row[3] == 1 and row[4] >= 1.08
    assert len(note.sent) == 1 and "no bet placed" in note.sent[0] and "Back Anna Smith @ 2.20" in note.sent[0]
    books["1.1"] = _book(a=(2.0, 80.0, 2.02))
    assert live.step(NOW) == 0                       # no second alert for the same player
    assert db.execute("SELECT pre_back, pre_ltp FROM dl_alert").fetchone() == (2.0, 2.02)
    books["1.1"] = _book(inplay=True)
    live.step(NOW)
    assert db.execute("SELECT inplay_at, pre_back FROM dl_alert").fetchone()[1] == 2.0  # frozen at last pre-play
    books["1.1"] = _book(status="CLOSED", res=("WINNER", "LOSER"))
    live.step(NOW)
    assert db.execute("SELECT result FROM dl_alert").fetchone()[0] == 1
    out = L.report(db)
    assert "settled 1, waiting 0" in out and "Telegram alerts (8%+)" in out and "1 won" in out
    assert "money at the alert price: median £40" in out


def test_logged_only_between_5_and_8_percent():
    db = sqlite3.connect(":memory:")
    note = Note()
    m = L.Model({"anna smith": {"fin": 0.03, "trend": 0.5, "n": 50}, "bob jones": {"fin": 0.0, "trend": 0.0, "n": 50}},
                {"anna smith", "bob jones"}, weights=(1.0, 1.5, 0.02))
    books = {"1.1": _book(a=(2.15, 30.0, 2.05), b=(1.9, 50, 1.95))}
    live = L.Live(None, db, note, m, markets_fn=lambda now: MARKETS[:1], books_fn=lambda ids: {i: books[i] for i in ids if i in books})
    live.step(NOW)
    rows = db.execute("SELECT telegram, edge FROM dl_alert").fetchall()
    assert rows and rows[0][0] == 0 and 1.05 <= rows[0][1] < 1.08 and note.sent == []


def test_cli_report():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartslive", lambda c: called.append(c)):
        m.main(["dartslive", "--report"])
    assert called


def test_ev_and_card():
    assert abs(L.ev(2.0, 0.5) - (0.5 * 0.98 - 0.5)) < 1e-9
    mk = [dict(MARKETS[0], competition="World Darts Championship 2027"),
          dict(MARKETS[1], competition="World Darts Championship 2027"),
          dict(MARKETS[0], market_id="1.9", competition="MODUS Super Series")]
    books = {"1.1": _book(), "1.2": _book(), "1.9": _book()}
    out = L.card(mk, books, _model(), "world championship", NOW)
    assert "Anna Smith v Bob Jones" in out and "✅ Anna Smith" in out and "EV +" in out
    assert "Not rated" in out and "New Guy" in out and out.count("Anna Smith v Bob Jones") == 1
    assert "MODUS" not in out
    allc = L.card(mk, books, _model(), None, NOW)
    assert allc.count("Anna Smith v Bob Jones") == 2


def test_saved_weights_used(tmp_path):
    db = sqlite3.connect(":memory:")
    L.ensure(db)
    db.execute("INSERT INTO dl_meta VALUES ('weights', '1.0,2.0,0.02')")
    from bbbot import dartsmc
    dartsmc.ensure(db)
    m = L.Model.build(db, refit=False)
    assert m.weights == (1.0, 2.0, 0.02)


def test_comp_match():
    assert L._comp_match("world championship", "World Darts Championship 2027")
    assert L._comp_match("world championship", "PDC World Championship")
    assert not L._comp_match("world championship", "Womens World Championship")
    assert not L._comp_match("world championship", "WDF World Youth Championship")
    assert not L._comp_match("world championship", "MODUS Super Series")


def test_stats_card(monkeypatch):
    from bbbot import dartsstat, darts180
    monkeypatch.setattr(darts180, "RATE_MIN", 1)
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    db.execute("INSERT INTO st_match (match_id, day, home, away, avg_h, avg_a, s180_h, s180_a, coacc_h, coacc_a, "
               "score_h, score_a, legs) VALUES (1,'2026-11-01','Anna Smith','Bob Jones',99.0,92.0,4,1,45.0,35.0,6,4,10)")
    st = L.player_stats(db)
    assert st["anna smith"]["s180_leg"] == 0.4 and st["bob jones"]["co"] == 35.0
    mk = [dict(MARKETS[0], competition="World Darts Championship", event_id="E1")]
    out = L.stats_card(mk, st, {"E1": [("Most 180s", [("Anna Smith", 1.8, 50.0), ("Bob Jones", 2.6, 20.0)])]})
    assert "Anna Smith: avg 99.0 · 180s/leg 0.40 · checkout 45% (1 matches)" in out
    assert "Most 180s: Anna Smith 1.80 (£50)" in out


def test_most_180s_and_zero_checkout():
    a, tie, b = L.most_180s(3.5, 3.5)
    assert abs(a - b) < 1e-9 and 0.14 < tie < 0.17 and abs(a + tie + b - 1) < 1e-9
    a, tie, b = L.most_180s(5.0, 2.0)
    assert a > 0.7 and b < 0.15
    from bbbot import dartsstat
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    db.execute("INSERT INTO st_match (match_id, day, home, away, coacc_h, coacc_a, score_h, score_a) "
               "VALUES (1,'2026-11-01','Anna Smith','Bob Jones',0,40.0,6,4)")
    db.execute("INSERT INTO st_match (match_id, day, home, away, coacc_h, coacc_a, score_h, score_a) "
               "VALUES (2,'2026-11-02','Anna Smith','Bob Jones',44.0,0,6,4)")
    st = L.player_stats(db)
    assert st["anna smith"]["co"] == 44.0 and st["bob jones"]["co"] == 40.0


def test_report_closing_line_value():
    import sqlite3
    from bbbot import dartslive
    db = sqlite3.connect(":memory:")
    dartslive.ensure(db)
    for i, (back, ltp, res) in enumerate(((2.2, 2.0, 1), (3.0, 3.3, 0), (1.9, 1.8, 0))):
        db.execute("INSERT INTO dl_alert (market_id, sel, day, back, back_size, pre_back, pre_ltp, result, telegram, "
                   "edge) VALUES (?,?,?,?,?,?,?,?,1,1.1)", (f"1.{i}", 1, "2027-01-01", back, 20.0, back, ltp, res))
    rep = dartslive.report(db)
    assert "closing line value: beat the last traded price before the off in 67%" in rep


def test_180_rate_weighted_and_needs_ten_matches():
    from bbbot import dartsstat, darts180
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    rows = [(i, "2026-%02d-%02d" % (1 + i // 28, 1 + i % 28), "Anna Smith", "Bob Jones", 0 if i < 20 else 10, 1,
             6, 4, 10) for i in range(40)]
    db.executemany("INSERT INTO st_match (match_id, day, home, away, s180_h, s180_a, score_h, score_a, legs) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", rows)
    st = L.player_stats(db)
    # 20 blank then 20 matches at 1.0/leg, half-life 20: (1 - 0.5) / (1 - 0.25) = 2/3
    # (the old flat last-20 rate would have said 1.0)
    assert abs(st["anna smith"]["s180_leg"] - 2 / 3) < 1e-9 and st["anna smith"]["n180"] == 40
    db2 = sqlite3.connect(":memory:")
    dartsstat.ensure(db2)
    db2.executemany("INSERT INTO st_match (match_id, day, home, away, s180_h, s180_a, score_h, score_a, legs) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", rows[:darts180.RATE_MIN - 1])
    assert L.player_stats(db2)["anna smith"]["s180_leg"] is None  # too few matches: no rate, no pick


def test_a_pass_that_trips_mid_write_lets_go_of_the_database(tmp_path, monkeypatch):
    """2 Jan 2027: every other darts job got 'database is locked'."""
    db, other = sqlite3.connect(tmp_path / "darts.sqlite"), sqlite3.connect(tmp_path / "darts.sqlite", timeout=0)
    side = mock.Mock()
    side.step.side_effect = lambda *_a: db.execute("UPDATE dl_alert SET pre_back = 1") and 1 / 0
    live = L.Live(mock.Mock(), db, Note(), _model(), markets_fn=lambda now: MARKETS[:1], books_fn=lambda ids: {"1.1": _book()}, side=side)
    monkeypatch.setattr(live, "_settle", lambda: None)
    free = []

    def nap(_s):
        other.execute("CREATE TABLE IF NOT EXISTS free (x)")
        other.commit()
        free.append(1)
        raise KeyboardInterrupt
    monkeypatch.setattr(L.time, "sleep", nap)
    try:
        live.run(stop_hour_utc=25)
    except KeyboardInterrupt:
        pass
    assert free == [1] and side.step.called


def test_settles_when_the_book_has_lines_in_it():
    """2 Jan 2027: a (runner, line) key tripped the settling, every pass, so no result went in."""
    db, books = sqlite3.connect(":memory:"), {"1.1": _book()}
    live = L.Live(None, db, Note(), _model(), markets_fn=lambda now: MARKETS[:1], books_fn=lambda ids: {i: books[i] for i in ids if i in books})
    assert live.step(NOW) == 1
    books["1.1"] = _book(status="CLOSED", res=("WINNER", "LOSER"))
    books["1.1"]["runners"][(11, 0.0)] = dict(books["1.1"]["runners"][11])
    live.step(NOW)
    assert db.execute("SELECT result FROM dl_alert").fetchone() == (1,)
