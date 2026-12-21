import bbbot.bspbot as _bb
_bb.OLD_ALERTS = True  # these tests check the (now muted) old-model messages
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bbbot import bspbot


class FakeNote:
    def __init__(self):
        self.sent = []

    def send(self, m):
        self.sent.append(m)


def test_match_decide_and_step(tmp_path):
    from bbbot.history import History
    from bbbot import values
    h = History(str(tmp_path / "h.sqlite"))
    values.log(h, [{"race_id": "r1", "horse_id": "h1", "horse": "Supreme George (IRE)", "race": "Doncaster 13:25",
                    "ours": .14, "price": 8.0, "bookie": "Bet365"},
                   {"race_id": "r2", "horse_id": "h2", "horse": "Premier Tenor", "race": "Doncaster 14:35",
                    "ours": .06, "price": 19.0, "bookie": "Sky"}], "2026-12-11")
    t0 = datetime(2026, 12, 11, 13, 25, tzinfo=timezone.utc)
    mk = [{"market_id": "1.1", "venue": "Doncaster", "start": t0, "runners": {11: "Supreme George", 12: "Other"}},
          {"market_id": "1.2", "venue": "Doncaster", "start": t0 + timedelta(minutes=70), "runners": {21: "Premier Tenor"}}]
    picks = bspbot.match(bspbot.picks_for(h.db, "2026-12-11"), mk)
    assert {p["sel"] for p in picks} == {11, 21}
    assert bspbot.decide(10.0, 8.5) == "bet" and bspbot.decide(10.0, 9.5) == "bet" and bspbot.decide(None, 9) == "bet"
    assert bspbot.decide(10.0, None) == "missed"
    assert bspbot.decide(10.0, 9.0, 0.35, "C4") == "bet" and bspbot.decide(10.0, 9.0, 0.15, "C2") == "c12"
    assert bspbot.decide(10.0, 9.0, 0.15, "IRE") == "bet" and bspbot.decide(10.0, 9.0, 0.29, "C3") == "bet"
    assert bspbot.decide(10.0, 9.0, 0.15, "C4", "⚠️ flopped on comeback, has won fresh") == "flop"
    assert bspbot.decide(10.0, 9.0, 0.15, "C4", "✅ needs a run - 2nd run back") == "bet"
    assert bspbot.decide(10.0, 9.0, 0.15, "C4", "🚩 inexperienced claimer (7lb, 1-4 wins in 12m)") == "claimer"
    assert bspbot.decide(40.0, 41.0) == "long" and bspbot.decide(30.0, 31.0) == "bet" and bspbot.decide(50.0, 40.0) == "long"

    prices = {"1.1": [10.0, 8.0], "1.2": [20.0, 21.0]}
    bot = bspbot.Bot(SimpleNamespace(), h.db, FakeNote(), "2026-12-11")
    calls = {"n": 0}

    def fake_prices(ids):
        out = {}
        for m in ids:
            seq = prices[m]
            px = seq[0] if calls["n"] == 0 or m == "1.2" and calls["n"] < 2 else seq[-1]
            out[m] = {"inplay": False, "runners": {11 if m == "1.1" else 21: (px, 50.0)}}
        calls["n"] += 1
        return out
    bot.prices = fake_prices
    bot.bsps = lambda ids: {("1.1", 11): 7.6, ("1.2", 21): 22.0}
    for p in picks:
        p.update(p10=None, p1=None, decision=None, bsp=None)
    bot.step(picks, t0 - timedelta(minutes=10))      # 10-min price for race 1
    bot.step(picks, t0 - timedelta(seconds=60))      # decide race 1: 10 -> 8 = backed 20% -> still a bet now
    assert "PAPER BET" in bot.note.sent[-1] and "backed late" in bot.note.sent[-1] and "Supreme George" in bot.note.sent[-1]
    bot.step(picks, t0 + timedelta(minutes=1))       # off: BSP stored
    t1 = t0 + timedelta(minutes=70)
    bot.step(picks, t1 - timedelta(minutes=10))
    more = bot.step(picks, t1 - timedelta(seconds=60))
    assert "PAPER BET" in bot.note.sent[-1] and "Premier Tenor" in bot.note.sent[-1]
    assert bot.step(picks, t1 + timedelta(minutes=2)) is False
    assert more is True
    # settle: Premier Tenor won at BSP 22
    rc = {"race_id": "r2", "runners": [{"horse_id": "h2", "horse": "Premier Tenor", "position": "1"}]}
    rc1 = {"race_id": "r1", "runners": [{"horse_id": "h1", "horse": "Supreme George (IRE)", "position": "4"}]}
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", ("r2", "2026-12-11", json.dumps(rc)))
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", ("r1", "2026-12-11", json.dumps(rc1)))
    rep = bspbot.report(h)
    assert "value paper bets: 2 · 1 won · +19.6pt" in rep


def test_holdup_rule(tmp_path):
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT)")
    h.db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT, style TEXT)")
    today = datetime.now(timezone.utc).date()
    for i in range(4):
        d = (today - timedelta(days=30 * (i + 1))).isoformat()
        h.db.execute("INSERT INTO races2 VALUES (?,?)", (f"x{i}", d))
        h.db.execute("INSERT INTO runs VALUES (?,?,?)", (f"x{i}", "Slow Coach (IRE)", "H"))
        h.db.execute("INSERT INTO runs VALUES (?,?,?)", (f"x{i}", "Pace Setter", "F"))
    t0 = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)
    mk = [{"market_id": "1.5", "name": "2m4f Hcap Hrd", "venue": "Ludlow", "start": t0,
           "runners": {5: "Slow Coach", 6: "Pace Setter"}},
          {"market_id": "1.6", "name": "6f Hcap", "venue": "Wolverhampton", "start": t0,
           "runners": {7: "Slow Coach"}}]
    c = bspbot.holdup_candidates(h.db, mk)
    assert [(p["horse"], p["market_id"]) for p in c] == [("Slow Coach", "1.5")]
    assert bspbot.decide_holdup(10.0, 8.8) == "bet" and bspbot.decide_holdup(10.0, 9.5) == "pass"
    assert bspbot.decide_holdup(50.0, 40.0) == "long" and bspbot.decide_holdup(36.0, 31.0) == "bet"
    note = FakeNote()
    bot = bspbot.Bot(SimpleNamespace(), h.db, note, "2026-12-11")
    seq = iter([10.0, 8.5])
    bot.prices = lambda ids: {"1.5": {"inplay": False, "runners": {5: (next(seq), 9.0)}}}
    bot.bsps = lambda ids: {("1.5", 5): 8.0}
    for p in c:
        p.update(p10=None, p1=None, decision=None, bsp=None)
    bot.step(c, t0 - timedelta(minutes=10))
    bot.step(c, t0 - timedelta(seconds=60))
    assert "HELD-UP + LATE MONEY" in note.sent[-1] and "Slow Coach" in note.sent[-1]
    assert h.db.execute("SELECT decision FROM holdpaper").fetchone()[0] == "bet"


def test_holdup_skips_value_list_horses(tmp_path):
    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT)")
    h.db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT, style TEXT)")
    today = datetime.now(timezone.utc).date()
    for i in range(4):
        d = (today - timedelta(days=30 * (i + 1))).isoformat()
        h.db.execute("INSERT INTO races2 VALUES (?,?)", (f"x{i}", d))
        for nm in ("Slow Coach", "Back Marker"):
            h.db.execute("INSERT INTO runs VALUES (?,?,?)", (f"x{i}", nm, "H"))
    t0 = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)
    mk = [{"market_id": "1.5", "name": "2m4f Hcap Hrd", "venue": "Ludlow", "start": t0,
           "runners": {5: "Slow Coach", 6: "Back Marker"}}]
    values.log(h, [{"race_id": "r", "horse_id": "hx", "horse": "Slow Coach (IRE)", "race": "Ludlow 13:00",
                    "ours": 0.2, "price": 9.0, "bookie": "Hill"}], "2026-12-11")
    bot = bspbot.Bot(SimpleNamespace(), h.db, FakeNote(), "2026-12-11")
    bot.markets = lambda: mk
    picks = bot.load()
    assert [(p["kind"], p["horse"]) for p in picks] == [("value", "Slow Coach (IRE)"), ("holdup", "Back Marker")]


def test_save_retries_when_db_locked(tmp_path):
    import sqlite3

    real = sqlite3.connect(str(tmp_path / "x.sqlite"))
    bspbot.ensure(real)

    class Flaky:
        fail = 1

        def execute(self, *a):
            if self.fail and a[0].startswith("INSERT"):
                self.fail -= 1
                raise sqlite3.OperationalError("database is locked")
            return real.execute(*a)

        def commit(self):
            real.commit()

    bot = bspbot.Bot(SimpleNamespace(), real, FakeNote(), "2026-12-12")
    bot.db = Flaky()
    t0 = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)
    p = {"kind": "value", "race_id": "r", "horse_id": "h", "horse": "Lost Bsp", "race": "Kelso 13:00",
         "market_id": "1.1", "sel": 1, "start": t0, "p10": 9.0, "p1": 9.0, "decision": "bet", "bsp": None}
    bot.prices = lambda ids: {}
    bot.bsps = lambda ids: {("1.1", 1): 9.4}
    assert bot.step([p], t0 + timedelta(minutes=1)) is True   # BSP found but the save hit a lock
    assert p.get("_dirty") and real.execute("SELECT COUNT(*) FROM bsppaper").fetchone()[0] == 0
    bot.step([p], t0 + timedelta(minutes=2))                  # retried
    assert real.execute("SELECT bsp FROM bsppaper").fetchone()[0] == 9.4 and not p.get("_dirty")


def test_plan_text(tmp_path):
    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    values.log(h, [{"race_id": "r1", "horse_id": "a", "horse": "Good One", "race": "Naas 15:20", "ours": 0.11, "price": 11.0,
                    "bookie": "Sky", "cls": "IRE"},
                   {"race_id": "r2", "horse_id": "b", "horse": "Big Edge", "race": "Plumpton 14:30", "ours": 0.11,
                    "price": 13.0, "bookie": "B365", "cls": "C5"}], "2026-12-14")
    txt = bspbot.plan_text(h.db, "2026-12-14")
    assert "2 paper bets" in txt and "✅ Naas 15:20 Good One +21%" in txt and "✅ Plumpton 14:30 Big Edge +43%" in txt


def test_drifters_and_big_edges_are_bet_but_tagged():
    from bbbot.bspbot import decide, tags
    assert decide(14.0, 15.0, 0.15, "C4", "", night=10.0) == "bet"
    assert decide(14.0, 15.0, 0.45, "C4", "", night=10.0) == "bet"
    assert tags({"edge": 0.45, "cls": "IRE", "night": 10.0, "p1": 15.0}) == ["⚡ edge 30%+", "🇮🇪 Ireland", "📉 drifted 1.5x+"]
    assert decide(14.0, 14.0, 0.15, "C4", "", night=10.0) == "bet"
    assert decide(14.0, 14.0, 0.15, "C4", "") == "bet"


def test_decide_skips_harrys_dec14_flags():
    from bbbot.bspbot import decide, left_out
    from bbbot.values import flags
    fl = "|".join(flags({"toks": ["TRIP MOVE × evidence (same code) = drop 4f+, never run at trip"]}))
    assert decide(9.0, 9.0, 0.15, "C5", fl) == "trip" and left_out({"flag": fl}) == "big trip change (4f+)"
    fl = "|".join(flags({"toks": ["FANCIED FLOP LTO × fitness = flop when fit, after a poor run"]}))
    assert decide(9.0, 9.0, 0.15, "C5", fl) == "fitflop"
    fl = "|".join(flags({"toks": ["2ND RUN BACK × comeback run = poor, never travelled"]}))
    assert decide(9.0, 9.0, 0.15, "C5", fl) == "notrav"
    fl = "|".join(flags({"toks": ["TRIP MOVE × evidence (same code) = drop 2-4f, never run at trip"]}))
    assert decide(9.0, 9.0, 0.15, "C5", fl) == "bet"


def test_one_per_race_keeps_biggest_edge_after_skips():
    from bbbot.bspbot import left_out, one_per_race
    ps = one_per_race([{"race": "A", "edge": 0.40, "flag": "⚠️ big trip change (4f+)"},
                       {"race": "A", "edge": 0.25, "flag": ""}, {"race": "A", "edge": 0.12, "flag": ""},
                       {"race": "B", "edge": 0.11, "flag": ""}])
    assert left_out(ps[0]) == "big trip change (4f+)"
    assert not left_out(ps[1]) and left_out(ps[2]).startswith("2nd pick") and not left_out(ps[3])


def test_flat_list_in_plan_and_load(tmp_path):
    from datetime import datetime, timedelta, timezone

    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    values.log(h, [{"race_id": "f1", "horse_id": "fa", "horse": "Flat One", "race": "Wolverhampton 17:30",
                    "ours": 0.12, "price": 11.0, "bookie": "Sky", "cls": "C6"},
                   {"race_id": "f1", "horse_id": "fb", "horse": "Flat Two", "race": "Wolverhampton 17:30",
                    "ours": 0.11, "price": 11.0, "bookie": "Sky", "cls": "C6"}], "2026-12-16", "valuepicks_flat")
    txt = bspbot.plan_text(h.db, "2026-12-16")
    assert "🏇 FLAT" in txt and "1 paper bets" in txt and "✅ Wolverhampton 17:30 Flat One +32%" in txt
    assert "⏭️ Wolverhampton 17:30 Flat Two +21% – 2nd pick in the race" in txt

    st = datetime.now(timezone.utc) + timedelta(hours=2)

    class B(bspbot.Bot):
        def markets(self):
            return [{"market_id": "1.9", "venue": "Wolverhampton", "start": st, "runners": {5: "Flat One", 6: "Flat Two"}}]
    bot = B.__new__(B)
    bot.db, bot.day = h.db, "2026-12-16"
    bspbot.ensure(h.db)
    ps = bot.load()
    assert {p["horse"]: p["kind"] for p in ps if p["kind"] == "flat"} == {"Flat One": "flat", "Flat Two": "flat"}
    p = next(p for p in ps if p["horse"] == "Flat One")
    p.update(p10=10.0, p1=10.0, decision="bet")
    assert bot.save(p) and h.db.execute("SELECT decision FROM flatpaper").fetchone() == ("bet",)
    assert bspbot.message(p).startswith("🏇 FLAT PAPER BET")
