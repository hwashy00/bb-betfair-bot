import sqlite3

import numpy as np

from bbbot import conditions as co
from bbbot.featuretable import COLS


def test_flags():
    win_2m_soft, lost_3m_good, lost_3m_gs, lost_2m_good = (16.0, 3, True), (24.0, 1, False), (24.0, 2, False), (16.5, 1, False)
    assert co.flags([win_2m_soft, lost_3m_good, lost_3m_good], 16.5, 1) == (True, False)
    assert co.flags([win_2m_soft, lost_3m_good, lost_2m_good], 16.5, 1) == (False, False)  # last run was at the right trip
    assert co.flags([win_2m_soft, lost_3m_gs, lost_2m_good], 20.0, 3) == (False, True)
    assert co.flags([win_2m_soft, lost_3m_good, lost_3m_gs], 20.0, 3) == (False, False)  # last run wasn't on good
    assert co.flags([win_2m_soft, (16.0, 1, True), lost_3m_gs, lost_2m_good], 20.0, 4) == (False, False)  # as good on quick
    assert co.flags([win_2m_soft, lost_3m_good, (24.0, 1, True)], 16.0, 3) == (False, False)  # won last time
    assert co.flags([win_2m_soft, lost_3m_good], 16.0, 3) == (False, False)


def test_report_finds_planted_money_and_bins_late_non_runners(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex60 REAL)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE bfhist (day TEXT, name TEXT, p60 REAL, a60 REAL)")
    rng = np.random.default_rng(1)

    def add(rid, day, hid, dist, won, bsp, crs="Newbury"):
        f.execute("INSERT INTO features (race_id, date, off, course, shape, going5, hcap, dist, horse_id, horse, bsp, won) VALUES"
                  " (?,?,?,?,'galloping-flat',1,1,?,?,?,?,?)", (rid, day, day, crs, dist, hid, hid, bsp, int(won)))
    courses = ["Newbury", "Aintree", "Ayr", "Doncaster", "Exeter", "Haydock"]
    for i in range(600):
        crs, day = courses[i % 6], f"2025-0{i % 5 + 5}-{i % 28 + 1:02d}"
        for k in range(4):
            hid = f"h{i}_{k}"
            angle = k == 0
            add(f"a{i}{k}", "2024-01-01", hid, 16.0, angle, 5.0)
            for m in (2, 3):
                add(f"b{i}{k}{m}", f"2024-0{m}-01", hid, 24.0, False, 5.0)
            nr = i % 10 == 0  # a 2.0 shot came out: the rest were all bigger an hour out
            p60 = 8.0 if nr else 4.0
            o.execute("INSERT INTO p10 VALUES (?,?,?)", (f"r{i}", hid, p60))
            add(f"r{i}", day, hid, 16.0, k == 1, (3.2 if angle else 4.4) * float(np.exp(rng.normal(0, 0.03))), crs)
        assert crs
    for c in (f, o, h):
        c.commit()
    d = co.load(str(tmp_path / "history.sqlite"), tmp_path)
    t = co.report(d)
    assert "2400 · binned for a likely late non-runner 240, for a missing price 0" in t
    j = t.split("JUDGED: either one - test tracks")[1].splitlines()[0]
    assert "move score 1.2" in j and "v 0.9" in j
    n = [int(x.split(": n")[1].split(" ")[0]) for x in t.splitlines() if "JUDGED" in x]
    assert sum(n) == 540 and "back at the right TRIP: n540" in t and "GROUND: n0 - too few" in t
