from datetime import datetime, timedelta, timezone

from bbbot import livetest
from bbbot.factors import SCHEMA
from bbbot.history import History


class Note:
    def __init__(self):
        self.sent = []

    def send(self, m):
        self.sent.append(m)


def test_steamer_and_rule6_logged(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    for rid, d, pos, st in (("A", "2026-11-01", 1, "P"), ("B", "2026-12-01", 5, "H")):
        h.db.execute("INSERT INTO races2 (race_id, date, off) VALUES (?,?,?)", (rid, d, d))
        h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, style) VALUES (?,?,?,?,0,?)",
                     (rid, "X", "Got A Dream", pos, st))
    h.db.commit()
    start = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    m1 = {"market_id": "1.1", "name": "2m1f Hcap Hrd", "venue": "Exeter", "start": start, "runners": {7: "Steamy"}}
    m2 = {"market_id": "1.2", "name": "2m4f Hcap Chs", "venue": "Exeter", "start": start, "runners": {9: "Got A Dream"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m1, m2])
    px = {"p60": {7: 10.0, 9: 9.0}, "p30": {7: 8.0, 9: 9.0}, "p10": {7: 8.0, 9: 8.0}}
    for snap, mins in (("p60", 58), ("p30", 28), ("p10", 8)):
        books = {"1.1": {"inplay": False, "runners": {7: (px[snap][7], 50)}},
                 "1.2": {"inplay": False, "runners": {9: (px[snap][9], 50)}}}
        lt.step(start - timedelta(minutes=mins), lambda ids, b=books: b)
    rules = {r[0] for r in h.db.execute("SELECT rule FROM livetest")}
    assert rules == {"A", "B"} and len(note.sent) == 2
    assert "paper bets yet" not in livetest.report(h)


def test_rule_c_stiff_novice(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("INSERT INTO races2 (race_id, date, off, course) VALUES ('A','2026-11-01','2026-11-01','Chepstow')")
    h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('A','X','Proven One',2,0)")
    h.db.commit()
    start = datetime(2026, 12, 17, 13, 15, tzinfo=timezone.utc)
    m = {"market_id": "1.3", "name": "2m1f Mdn Hrd", "venue": "Exeter", "start": start,
         "runners": {5: "Proven One", 6: "Never There"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m])
    lt.step(start - timedelta(minutes=28), lambda ids: {"1.3": {"inplay": False, "runners": {5: (6.0, 20), 6: (5.0, 20)}}})
    got = [r[0] for r in h.db.execute("SELECT horse FROM livetest WHERE rule='C'")]
    assert got == ["Proven One"] and "STIFF-TRACK NOVICE" in note.sent[0]
    assert livetest.is_stiff_novice("3m Nov Chs", "Cheltenham") and not livetest.is_stiff_novice("2m Hcap Hrd", "Exeter")
