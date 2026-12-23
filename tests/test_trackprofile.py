import sqlite3

from bbbot import trackprofile as tp
from bbbot.factors import SCHEMA
from bbbot.featuretable import COLS


def test_profile_keeps_the_check_years_out(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for sc in SCHEMA:
        h.execute(sc)

    def add(rid, day, hid, crs, won, bsp=5.0, hcap=1):
        f.execute("INSERT INTO features (race_id, date, off, course, code, hcap, cls, dist, going5, field, horse_id, horse, wt, bsp, won,"
                  " pos1, age, days_off, n_jumps) VALUES (?,?,?,?,'H',?,7,16.5,3,8,?,?,150,?,?,2,6,30,8)", (rid, day, day, crs, hcap, hid, hid, bsp, won))
        h.execute("INSERT INTO runs (race_id, horse_id, horse, style) VALUES (?,?,?,?)", (rid, hid, hid, "F" if won else "H"))
    for i in range(30):
        add(f"p{i}", "2018-01-01", f"h{i}", "Kelso", 0)
        add(f"a{i // 5}", "2018-04-01", f"h{i}", "Aintree", int(i % 5 == 0))
        add(f"b{i // 5}", "2024-04-01", f"h{i}", "Aintree", 1)
        add(f"c{i // 5}", "2026-04-01", f"h{i}", "Aintree", 1)
    f.commit()
    h.commit()
    t = tp.run(str(tmp_path / "history.sqlite"), tmp_path, "aintree")
    assert "6 races, 5 runners on average · by class: Class 3: 6" in t
    assert "every horse: 30 ran · 6 won v 6.0 expected" in t and "soft: 30 ran" in t
    assert "Kelso: 30 ran" in t and "first time here: 30 ran" in t and "won here before" not in t
    assert "led: 30 ran · 30 won" in t.split("HOW THEY WERE RIDDEN")[1]  # 2024 only: 2026 is never read
