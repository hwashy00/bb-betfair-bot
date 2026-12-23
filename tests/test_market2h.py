import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import market2h as mk
from bbbot.featuretable import COLS

OFF = datetime(2025, 11, 5, 15, tzinfo=timezone.utc)


def _odds(ex, bk):
    """ex / bk = [(minutes before the off, price)]"""
    def h(x):
        return [{"decimal": str(p), "changed_at": (OFF - timedelta(minutes=m)).isoformat()} for m, p in x]
    return [{"bookmaker": "Betfair Exchange", "history": h(ex)}] + [{"bookmaker": f"B{k}", "history": h(bk)} for k in range(3)]


def test_snap_never_sees_past_two_hours():
    s = mk.snap(_odds([(400, 10.0), (200, 9.0), (150, 8.0), (119, 2.0)], [(400, 7.0), (130, 6.0), (60, 1.5)]), OFF)
    assert (s["ex"], s["ex_hr"], s["ex_am"], s["bk"], s["bk_hr"], s["bk_am"]) == (8.0, 9.0, 10.0, 6.0, 7.0, 7.0)
    assert s["age"] == 30 and s["ticks"] == 1
    assert mk.snap(_odds([(100, 5.0)], [(400, 5.0)]), OFF) is None


def _runner(ex=4.0, bk=3.8, field=4, bsp=4.0, **k):
    return dict(course="Ayr", field=field, bsp=bsp, won=0, ex=ex, ex_hr=ex, ex_am=np.nan, bk=bk, bk_hr=bk, bk_am=np.nan,
                age=5.0, ticks=2, **k)


def test_half_priced_and_late_non_runner_races_are_binned():
    d, why = mk.build({"ok": [_runner() for _ in range(4)], "short": [_runner() for _ in range(3)],
                       "gone": [_runner(ex=5.0) for _ in range(4)],
                       "none": [_runner() for _ in range(3)] + [dict(course="Ayr", field=4, bsp=4.0, won=0)]})
    assert set(d["race"]) == {"ok"} and len(d["bsp"]) == 4 and np.isfinite(d["X"]).all()
    assert why == {"not every horse priced": 2, "late non-runner": 1}


def _made_up(edge, seed=1, n=6000):
    r = np.random.default_rng(seed)
    X = r.normal(size=(n, len(mk.NAMES)))
    ex = r.uniform(3, 20, n)
    bsp = np.maximum(1.05, ex * np.exp(0.10 + r.normal(0, 0.2, n) - (0.2 * X[:, 2] if edge else 0)))
    course = np.array(["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], object)[r.integers(0, 6, n)]
    return dict(X=X, ex=ex, bsp=bsp, won=r.random(n) < 1 / bsp, course=course, race=np.array([f"r{k // 8}" for k in range(n)], object))


def test_finds_a_planted_edge_and_nothing_in_noise():
    why = {"late non-runner": 0}
    good = mk.report(_made_up(True), why)
    assert "PASSED on both halves" in good and "Betfair bigger than the bookies' fair price (good)" in good
    assert not any("PASSED" in mk.report(_made_up(False, s), why) for s in range(5))


def test_load_gb_handicap_hurdles_2025_only(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, region TEXT)")
    for rid, year, reg, code, hc in (("gb", 2025, "GB", "H", 1), ("ire", 2025, "IRE", "H", 1), ("ch", 2025, "GB", "C", 1),
                                     ("nov", 2025, "GB", "H", 0), ("lock", 2026, "GB", "H", 1)):
        h.execute("INSERT INTO races2 VALUES (?,?,?)", (rid, f"{year}-11-05", reg))
        for k in range(4):
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, field, bsp, won) VALUES (?,?,?,?,'Ayr',?,?,4,4.0,0)",
                      (rid, f"{rid}{k}", f"{year}-11-05", OFF.replace(year=year).isoformat(), code, hc))
            o.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}{k}", zlib.compress(json.dumps(
                _odds([(300, 3.9)], [(300, 3.6)])).encode())))
    for c in (f, o, h):
        c.commit()
    d, _why = mk.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert set(d["race"]) == {"gb"} and len(d["bsp"]) == 4


def test_by_class_only_says_yes_when_class_5_really_is_better():
    from bbbot.formlines import level
    assert [level(c, "", "GB") for c in ("Class 3", "Class 4", "Class 5")] == [7, 8, 9]

    def data(seed, extra):
        d = _made_up(True, seed, 9000)
        d["cls"] = np.random.default_rng(seed).integers(7, 10, 9000).astype(float)
        five = (d["cls"] == 9) & (d["X"][:, 2] > 0.5)
        d["bsp"] = np.where(five, np.maximum(1.05, d["bsp"] * (1 - extra)), d["bsp"])
        return d
    t = mk.by_class(data(1, 0.3), {"late non-runner": 0})
    assert "YES - Class 5 is easier to beat" in t and "CLASS 1-3" in t and "Class 5 against Class 4: test +" in t
    assert not any("YES" in mk.by_class(data(s, 0.0), {}) for s in range(5))
