import sqlite3

from bbbot import gofront as gf
from bbbot.factors import SCHEMA
from bbbot.featuretable import COLS


def test_habit():
    assert gf.habit(["F", None, "H", "F"]) == "usually leads"
    assert gf.habit(["P", "P", "F"]) == "usually prominent"
    assert gf.habit(["H", "H", "M"]) == "usually held up"
    assert gf.habit(["F"]) is None and gf.habit([None] * 6 + ["F", "F"]) is None


def test_only_earlier_runs_count_and_2026_stays_out(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex10 REAL, ex60 REAL)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for sc in SCHEMA:
        h.execute(sc)
    for rid, day, crs in (("p1", "2025-01-01", "Kelso"), ("p2", "2025-02-01", "Kelso"), ("x", "2025-05-01", "Stratford"),
                          ("y", "2026-05-01", "Stratford"), ("z", "2025-06-01", "Kelso")):
        h.execute("INSERT INTO races2 (race_id, date, course, type) VALUES (?,?,?,'Hurdle')", (rid, day, crs))
        for k, past in enumerate("FHH"):  # horse 0 always led before; horse 1 leads only today
            sty = ("H" if k == 0 else "F") if rid == "x" else past
            h.execute("INSERT INTO runs (race_id, horse_id, horse, style) VALUES (?,?,?,?)", (rid, f"h{k}", f"H{k}", sty))
            f.execute("INSERT INTO features (race_id, horse_id, horse, date, course, code, hcap, field, bsp, won) VALUES (?,?,?,?,?,'H',1,3,3.0,?)",
                      (rid, f"h{k}", f"H{k}", day, crs, int(k == 0)))
            o.execute("INSERT INTO p10 VALUES (?,?,2.5,2.9)", (rid, f"h{k}"))
    for c in (f, o, h):
        c.commit()
    rows = gf.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert len(rows) == 3 and {r["horse"]: r["habit"] for r in rows} == {"H0": "usually leads", "H1": "usually held up", "H2": "usually held up"}
    t = gf.report(rows)
    assert "usually leads (JUDGED): 1 ran · 1 won v 0.3 expected" in t and "only one in the race: 1 ran" in t and "Stratford: 1 ran" in t
    assert "they really did lead 0% of the time" in t
