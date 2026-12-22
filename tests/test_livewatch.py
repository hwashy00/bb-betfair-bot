import sqlite3
from datetime import datetime, timedelta, timezone

from bbbot import livereplay, livetest, livewatch
from bbbot.factors import SCHEMA
from bbbot.history import History

DAY = "2026-12-22"
T0 = datetime(2026, 12, 22, 10, 56, tzinfo=timezone.utc)


def _mk(i, start):
    return {"market_id": f"m{i}", "venue": "Lingfield", "start": start, "name": "2m Hcap Hrd", "runners": {1: "A"}}


def test_warns_once_an_hour_and_only_when_races_are_missed(tmp_path):
    db = sqlite3.connect(":memory:")
    livetest.ensure(db)
    st = tmp_path / "s.json"
    ms = [_mk(i, datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc) + timedelta(minutes=30 * i)) for i in range(4)]
    early = _mk(9, datetime(2026, 12, 22, 11, 20, tzinfo=timezone.utc))  # its window opened before the bot started
    livewatch.register(db, DAY, ms + [early], T0)
    none = lambda: 1 / 0  # noqa: E731 - must not be asked while the bot is known to be on
    at = lambda h, m: datetime(2026, 12, 22, h, m, tzinfo=timezone.utc)  # noqa: E731
    assert livewatch.check(db, DAY, at(11, 37), none, st) is None  # 12:00's window is still settling
    db.execute("INSERT INTO livepx VALUES (?,?,1,'p30',5.0)", (DAY, "m0"))
    assert livewatch.check(db, DAY, at(11, 40), none, st) is None
    t = livewatch.check(db, DAY, at(12, 10), none, st)  # 12:30 missed
    assert "1 of 2 races" in t and "12:30 Lingfield" in t
    assert livewatch.check(db, DAY, at(12, 40), none, st) is None  # 13:00 missed too, but inside the hour
    assert "3 of 4 races" in livewatch.check(db, DAY, at(13, 12), none, st)
    assert livewatch.check(db, DAY, at(15, 0), none, st) is None  # nothing new
    db.execute("UPDATE livemkt SET closed=1 WHERE market_id != 'm0'")
    assert livewatch.missed(db, DAY, at(15, 0))[0] == []


def test_warns_if_the_bot_never_started(tmp_path):
    db = sqlite3.connect(":memory:")
    livetest.ensure(db)
    st = tmp_path / "s.json"
    assert livewatch.check(db, DAY, T0, lambda: 20, st) is None  # too early to say
    assert livewatch.check(db, DAY, T0 + timedelta(minutes=30), lambda: 0, st) is None  # no racing
    assert "ISN'T RUNNING" in livewatch.check(db, DAY, T0 + timedelta(minutes=30), lambda: 20, st)
    assert livewatch.check(db, DAY, T0 + timedelta(minutes=40), lambda: 20, st) is None


def test_empty_prices_are_tried_again(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    m = _mk(1, datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc))
    lt = livetest.LiveTest(h.db, livereplay._Quiet(), DAY, [m])
    lt.register()
    now = m["start"] - timedelta(minutes=29)
    lt.step(now, lambda ids: {})
    assert lt.due(now)
    lt.step(now, lambda ids: {"m1": {"inplay": False, "runners": {1: (5.0, 9)}}})
    assert not lt.due(now)
    m2 = {**m, "market_id": "m2"}
    lt.markets.append(m2)
    livewatch.register(h.db, DAY, [m2])
    lt.step(now, lambda ids: {"m2": {"status": "CLOSED", "inplay": False, "runners": {}}})
    assert h.db.execute("SELECT closed FROM livemkt WHERE market_id='m2'").fetchone()[0] == 1


def test_replay_runs_the_live_rules_and_leaves_the_tally_alone(tmp_path):
    path = str(tmp_path / "h.sqlite")
    h = History(path)
    for sc in SCHEMA:
        h.db.execute(sc)
    livetest.ensure(h.db)
    h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, hcap) VALUES ('r1','2026-12-18','','Fakenham','Hurdle',1)")
    odds = {}
    for k, (a, b) in enumerate(((12.0, 8.0), (4.0, 4.4), (6.0, 6.0)), 1):  # horse 1 shortens 12 -> 8
        h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, bsp) VALUES ('r1',?,?,?,0,?)",
                     (f"h{k}", f"Horse {'ABC'[k - 1]}", k, b))
        odds[f"h{k}"] = [{"bookmaker": "Bet365", "history": [{"decimal": "2", "changed_at": "2026-12-18T08:00:00+00:00"}]},
                         {"bookmaker": "Betfair Exchange", "history": [
                             {"decimal": str(b), "changed_at": "2026-12-18T13:20:00+00:00"},
                             {"decimal": str(a), "changed_at": "2026-12-18T09:00:00+00:00"},
                             {"decimal": "1.5", "changed_at": "2026-12-18T13:58:00+00:00"}]}]
    h.db.commit()
    before = h.db.execute("SELECT COUNT(*) FROM livetest").fetchone()

    class Api:
        def _get(self, p, **kw):
            if "racecards" in p:
                return {"total": 1, "racecards": [{"race_id": "r1", "type": "Hurdle", "region": "GB", "course": "Fakenham",
                        "race_name": "Test Handicap Hurdle", "off_dt": "2026-12-18T14:00:00+00:00",
                        "runners": [{"horse_id": f"h{k}", "horse": f"Horse {'ABC'[k - 1]} (IRE)"} for k in (1, 2, 3)]}]} \
                    if kw["date"] == "2026-12-18" else {"total": 0, "racecards": []}
            return {"odds": odds[p.split("/")[-1]]}
    t = livereplay.run(path, str(tmp_path / "r.sqlite"), Api(), ["2026-12-18"])
    assert "3 of 3 runners priced · 1 bets" in t and "A 14:00 Fakenham Horse A @ 8.00 (SP 8.00) -> WON" in t
    assert "A: 1 bets, 1 won, +6.9 pts" in t
    c = sqlite3.connect(path)
    assert c.execute("SELECT COUNT(*) FROM livetest").fetchone() == before
    assert c.execute("SELECT COUNT(*) FROM livepx").fetchone() == (0,)
    s = livereplay._sandbox(path, "2026-12-18")
    assert s.execute("SELECT COUNT(*) FROM races2").fetchone() == (0,)  # the day's own results are hidden
