import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import askprice as ap
from bbbot.featuretable import COLS


def test_ticks():
    assert [ap.tick_up(x) for x in (1.5, 2.011, 4.41, 11.0, 11.1, 22.3, 101)] == [1.5, 2.02, 4.5, 11.0, 11.5, 23.0, 110.0]


def test_orders_ignore_prices_after_the_off_and_before_the_order():
    off = datetime(2025, 11, 5, 14, tzinfo=timezone.utc)
    line = [(off - timedelta(hours=5), 9.0), (off - timedelta(hours=4, minutes=30), 5.0), (off - timedelta(minutes=30), 6.0),
            (off + timedelta(minutes=1), 50.0)]
    assert ap.orders(line, off) == [(5.0, 6.0)] * 3
    assert ap.orders([(off - timedelta(minutes=30), 6.0)], off)[2] == (0.0, 0.0)  # nothing on offer an hour out


def test_only_drifters_get_matched_so_it_is_no_better_than_sp(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex60 REAL)")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    sqlite3.connect(tmp_path / "history.sqlite").execute("CREATE TABLE x (a)")
    for k, (sp, late) in enumerate(((8.0, "8.0"), (3.0, "3.0")) * 50):  # 5.0 early; half drift to 8, half are backed to 3
        f.execute("INSERT INTO features (race_id, horse_id, date, off, course, bsp, won) VALUES (?,?,'2025-11-05',"
                  "'2025-11-05T14:00:00+00:00',?,?,0)", (f"r{k // 2}", f"h{k}", f"C{k % 9}", sp))
        line = [{"bookmaker": "Betfair Exchange", "history": [{"decimal": "5.0", "changed_at": "2025-11-05T08:00:00+00:00"},
                                                              {"decimal": late, "changed_at": "2025-11-05T13:30:00+00:00"}]}]
        o.execute("INSERT INTO raw10 VALUES (?,?,?)", (f"r{k // 2}", f"h{k}", zlib.compress(json.dumps(line).encode())))
        o.execute("INSERT INTO p10 VALUES (?,?,1.9)", (f"r{k // 2}", f"h{k}"))
    f.commit()
    o.commit()
    d = ap.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert len(d["bsp"]) == 100
    t = ap.report(d)
    one = t.split("1 HOUR BEFORE")[1]
    assert "ask 10% more: matched 50%" in one and "test tracks -" in one  # got 5.5 about horses that went off at 8.0
    assert np.isclose(ap.worth(np.array([5.5]), np.array([8.0]))[0], (1 + 4.5 * 0.98) / 8 - 1)
