from bbbot import cardnotes
from bbbot.factors import SCHEMA
from bbbot.history import History


class FakeApi:
    def racecards(self, day="today"):
        return [{"course": "Exeter", "date": "2026-12-17", "off_time": "1:45", "race_name": "Kenn Handicap Hurdle",
                 "type": "Hurdle", "race_class": "Class 4", "distance": "2m1f", "going": "Soft",
                 "runners": [{"horse_id": "X", "horse": "Got A Dream", "trainer": "Nicky Martin"},
                             {"horse_id": "Y", "horse": "Plain Horse", "trainer": "Someone"}]}]


def test_cardnotes_flags_rule6(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    for rid, d, crs, pos, st in (("A", "2026-10-01", "Warwick", 1, "P"), ("B", "2026-11-20", "Exeter", 6, "H")):
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, going, field) VALUES (?,?,?,?,?,?,?)",
                     (rid, d, d, crs, "Hurdle", "Good", 8))
        h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, style) VALUES (?,?,?,?,0,8,?)",
                     (rid, "X", "Got A Dream", pos, st))
    h.db.commit()
    out = cardnotes.run(h, FakeApi())
    assert "RULE 6" in out and "STEAMER RULE race" in out and "stiff-track beaten" in out
    assert "Plain Horse: no runs on file" in out
