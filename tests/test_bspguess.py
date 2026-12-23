import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import bspguess as bg
from bbbot.featuretable import COLS

OFF = datetime(2025, 11, 5, 14, tzinfo=timezone.utc)
EVE = datetime(2025, 11, 4, 18, tzinfo=timezone.utc)  # 6pm UK, winter


def _bk(name, *x):
    return {"bookmaker": name, "history": [{"decimal": p, "changed_at": t.isoformat()} for t, p in x]}


def test_book_is_6pm_the_night_before_and_no_later():
    assert bg.night(OFF) == EVE and bg.night(datetime(2025, 7, 5, 14, tzinfo=timezone.utc)).astimezone(timezone.utc).hour == 17
    h = timedelta(hours=1)
    now, first = bg.book([_bk("A", (EVE - 3 * h, "9.0"), (EVE - h, "8.0"), (EVE + h, "5.0")), _bk("B", (EVE + h, "7.0")),
                          _bk("Betfair Exchange", (EVE - h, "20")), _bk("C", (EVE - 2 * h, "9.0"), (EVE - h, "0"))], EVE)
    assert now == {"A": 8.0} and first == {"A": 9.0}


def _r(p=3.4, late=3.4, field=4, n=3, bsp=4.0):
    return dict(course="Ayr", field=field, bsp=bsp, won=0, now={f"B{k}": p for k in range(n)}, first={f"B{k}": p for k in range(n)}, late=late,
                facts=[0.0] * len(bg.FACTS))


def test_build_takes_the_margin_out_and_bins_bad_races():
    d, why = bg.build({"ok": [_r() for _ in range(4)], "gone": [_r(p=4.2) for _ in range(4)], "gone2": [_r(late=3.0) for _ in range(4)],
                       "thin": [_r(n=2)] + [_r() for _ in range(3)], "short": [_r() for _ in range(3)]})
    assert set(d["race"]) == {"ok"} and np.allclose(d["fair"], 4.0) and np.allclose(d["avg"], 3.4)
    assert why == {"a horse came out": 2, "not every horse priced by 3+ bookies": 2}


def _made_up(edge, seed=1, races=900):
    """Bookies all share an opinion; SP = that opinion plus noise. With an edge, one bookie is sometimes well out of line."""
    r = np.random.default_rng(seed)
    courses, out = ["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], {}
    for k in range(races):
        s = np.exp(r.normal(0, 0.6, 8))
        p = s / s.sum()
        crs, rs = courses[r.integers(0, 6)], []
        q = p * np.exp(r.normal(0, 0.15, 8))
        q /= q.sum()
        w = r.choice(8, p=q)
        for j in range(8):
            base = 1 / (p[j] * 1.2)
            now = {f"B{b}": max(1.05, base * float(np.exp(r.normal(0, 0.03)))) for b in range(8)}
            if edge and r.random() < 0.15:
                now["B0"] = base * 1.6
            rs.append(dict(course=crs, field=8, bsp=1 / q[j], won=int(j == w), now=now, first=dict(now), late=base,
                           facts=list(r.normal(size=len(bg.FACTS)))))
        out[f"r{k}"] = rs
    return bg.build(out)


def test_level_and_only_passes_when_a_bookie_really_is_out_of_line():
    d, why = _made_up(True)
    t = bg.report(d, why)
    assert "PASSED · worth" in t
    held = np.array([c in ("Ayr", "Exeter") for c in d["course"]])
    sp, _c = bg.guess(d, held)
    m = (sp > 4) & (sp < 16)
    assert abs(np.mean(sp[m] / d["bsp"][m]) - 1) < 0.03  # a bet at our SP is worth nothing
    for s in range(3):
        assert "PASSED" not in bg.report(*_made_up(False, s))


def test_load_gb_handicaps_2025(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, region TEXT)")
    for rid, year, reg, hc in (("gb", 2025, "GB", 1), ("ire", 2025, "IRE", 1), ("nov", 2025, "GB", 0), ("lock", 2026, "GB", 1)):
        off = OFF.replace(year=year)
        h.execute("INSERT INTO races2 VALUES (?,?,?)", (rid, f"{year}-11-05", reg))
        for k in range(4):
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, field, bsp, won, cls) VALUES (?,?,?,?,'Ayr','C',?,4,4.0,0,9)",
                      (rid, f"{rid}{k}", f"{year}-11-05", off.isoformat(), hc))
            o.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}{k}", zlib.compress(json.dumps(
                [_bk(b, (off - timedelta(hours=26), "3.5"), (off - timedelta(hours=2), "3.45")) for b in "ABC"]).encode())))
    for c in (f, o, h):
        c.commit()
    d, _w = bg.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert set(d["race"]) == {"gb"} and np.allclose(d["best"], 3.5) and d["F"].shape == (4, len(bg.FACTS))
