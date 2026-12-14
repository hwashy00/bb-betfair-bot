import sqlite3
from datetime import datetime, timezone

from bbbot import dartshcap, dartshcaplive as L


class Note:
    def __init__(self):
        self.sent = []

    def send(self, t):
        self.sent.append(t)


def _setup(sets=False):
    db = sqlite3.connect(":memory:")
    note = Note()
    side = {"E1": {"hc": ("2.1", [(11, "Fav Guy"), (22, "Dog Guy")]), "n": 6, "sets": sets}}
    state = {"status": "OPEN", "inplay": False}
    p = 0.75
    d = dartshcap.score_probs(p, 6)
    fair_fav_m25 = 1 / dartshcap.cover(d, -2.5, True)
    fair_dog_p25 = 1 / dartshcap.cover(d, 2.5, False)

    def books(ids):
        out = {}
        for mid in ids:
            if state["status"] == "CLOSED":
                rs = {(11, -2.5): {"status": "WINNER"}, (22, 2.5): {"status": "LOSER"},
                      (11, -1.5): {"status": "WINNER"}, 11: {"status": "WINNER"}}
            else:
                rs = {(11, -2.5): {"status": "ACTIVE", "back": round(fair_fav_m25 * 1.2, 2), "size": 40.0},  # value
                      (22, 2.5): {"status": "ACTIVE", "back": round(fair_dog_p25 * 0.95, 2), "size": 30.0},  # no
                      (11, -1.5): {"status": "ACTIVE", "back": 1.2, "size": 50.0},  # outside 1.5-3
                      (11, -2.0): {"status": "ACTIVE", "back": 9.0, "size": 5.0},   # whole line: ignored
                      11: {"status": "ACTIVE", "back": 1.2}}
            out[mid] = {"status": state["status"], "inplay": state["inplay"], "runners": rs}
        return out

    w = L.HcapWatch(None, db, note, side_fn=lambda ids: {k: v for k, v in side.items() if k in ids}, books_fn=books)
    watch = {"1.1": {"market_id": "1.1", "event": "Fav Guy v Dog Guy", "event_id": "E1",
                     "runners": [(11, "Fav Guy"), (22, "Dog Guy")]}}
    mo = {"1.1": {"status": "OPEN", "inplay": False,
                  "runners": {11: {"ltp": 1 / p, "back": 1 / p}, 22: {"ltp": 1 / (1 - p), "back": 1 / (1 - p)}}}}
    return db, note, w, watch, mo, state


def test_alert_settle_report():
    db, note, w, watch, mo, state = _setup()
    now = datetime(2027, 2, 5, 19, tzinfo=timezone.utc)
    assert w.step(now, watch, mo) == 1
    assert w.step(now, watch, mo) == 0  # once per line
    row = db.execute("SELECT name, hc, fav, first_to, edge, telegram FROM dh_alert").fetchone()
    assert row[:4] == ("Fav Guy", -2.5, 1, 6) and 1.15 < row[4] < 1.25 and row[5] == 1
    assert len(note.sent) == 1 and "Back Fav Guy -2.5 legs" in note.sent[0] and "test - no bet placed" in note.sent[0]
    state["status"] = "CLOSED"
    w.step(now, watch, mo)
    assert db.execute("SELECT result FROM dh_alert").fetchone()[0] == 1
    rep = L.report(db)
    assert "settled 1" in rep and "1 won" in rep


def test_sets_skipped_and_inplay():
    db, note, w, watch, mo, state = _setup(sets=True)
    now = datetime(2027, 2, 5, 19, tzinfo=timezone.utc)
    assert w.step(now, watch, mo) == 0
    db2, note2, w2, watch2, mo2, state2 = _setup()
    mo2["1.1"]["inplay"] = True  # match odds in-play: not watched any more
    assert w2.step(now, watch2, mo2) == 0


def test_live_loop_calls_hcap():
    from bbbot import dartslive
    calls = []

    class H:
        def step(self, now, watch, books):
            calls.append((watch, books))
            return 2

    db = sqlite3.connect(":memory:")
    model = dartslive.Model({}, set())
    mk = [{"market_id": "1.1", "event": "A v B", "event_id": "E1", "start": None, "runners": [(1, "A"), (2, "B")]}]
    books = lambda ids: {i: {"status": "OPEN", "inplay": False,
                             "runners": {1: {"status": "ACTIVE", "back": 2.0, "size": 5, "ltp": 2.0},
                                         2: {"status": "ACTIVE", "back": 2.0, "size": 5, "ltp": 2.0}}} for i in ids}
    live = dartslive.Live(None, db, Note(), model, markets_fn=lambda now: mk, books_fn=books, hcap=H())
    assert live.step(datetime(2027, 2, 5, 19, tzinfo=timezone.utc)) == 2 and calls
