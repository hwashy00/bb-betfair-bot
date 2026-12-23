import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import earlysteam as es
from bbbot.featuretable import COLS

OFF = datetime(2025, 11, 5, 14, tzinfo=timezone.utc)


def _line(*x):
    return [(OFF - timedelta(minutes=m), p) for m, p in x]


def test_prices_are_the_ones_on_offer_at_the_time():
    assert es.at(_line((200, 12.0), (90, 10.0), (31, 8.0), (29, 4.0)), OFF) == [12.0, 10.0, 8.0]
    assert es.at(_line((100, 5.0)), OFF) == [0.0, 5.0, 5.0]


def test_build_bins_bad_races_and_caps_on_the_30_minute_price():
    def r(p, bsp=4.0, field=4):
        return ("Ayr", 9, field, bsp, 0, list(p))
    ok = [r((30.0, 25.0, 20.0)), r((2.2, 2.2, 2.2)), r((2.2, 2.2, 2.2)), r((3.0, 3.0, 26.0))]
    d, why = es.build({"ok": ok, "gone": [r((4.5, 4.0, 3.8))] * 4, "short": ok[:3], "none": ok[:3] + [r((0.0, 4.0, 4.0))]})
    assert list(d["p30"]) == [20.0, 2.2, 2.2] and why == {"not every horse priced": 2, "late non-runner": 1}


def _data(edge, seed=1, n=8000):
    r = np.random.default_rng(seed)
    p120 = r.uniform(4, 24, n)
    p30 = p120 * np.exp(r.normal(0.02, 0.2, n))
    A = p30 / p120 <= 0.8
    bsp = np.maximum(1.05, p30 * np.exp(0.06 + r.normal(0, 0.12, n) - (0.2 * A if edge else 0)))
    course = np.array(["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], object)[r.integers(0, 6, n)]
    d = dict(race=np.array([f"r{k // 8}" for k in range(n)], object), course=course, cls=r.integers(7, 10, n).astype(float),
             bsp=bsp, won=(r.random(n) < 1 / bsp).astype(float), p120=p120, p60=np.sqrt(p120 * p30), p30=p30)
    k = p30 <= 21
    return {c: v[k] for c, v in d.items()}


def test_passes_only_when_the_money_keeps_coming():
    assert es.report(_data(True), {}).endswith("PASSED")
    assert all(es.report(_data(False, s), {}).endswith("FAILED") for s in range(5))
    d = _data(True)
    few = {c: v[(d["p30"] / d["p120"] > 0.8) | (np.arange(len(d["p30"])) % 30 == 0)] for c, v in d.items()}
    assert "TOO FEW TO JUDGE" in es.report(few, {})


def test_load_gb_handicap_hurdles_never_2026(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, region TEXT)")
    for rid, year, reg, code in (("gb", 2025, "GB", "H"), ("ire", 2025, "IRE", "H"), ("ch", 2025, "GB", "C"), ("lock", 2026, "GB", "H")):
        off = OFF.replace(year=year)
        h.execute("INSERT INTO races2 VALUES (?,?,?)", (rid, f"{year}-11-05", reg))
        for k in range(4):
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, field, bsp, won, cls) VALUES"
                      " (?,?,?,?,'Ayr',?,1,4,3.0,0,9)", (rid, f"{rid}{k}", f"{year}-11-05", off.isoformat(), code))
            hist = [{"decimal": p, "changed_at": (off - timedelta(minutes=m)).isoformat()} for m, p in ((300, "3.9"), (40, "3.1"), (5, "2.0"))]
            o.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}{k}", zlib.compress(json.dumps(
                [{"bookmaker": "Betfair Exchange", "history": hist}]).encode())))
    for c in (f, o, h):
        c.commit()
    d, _w = es.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert set(d["race"]) == {"gb"} and list(d["p120"]) == [3.9] * 4 and list(d["p30"]) == [3.1] * 4
