import numpy as np

from bbbot import ltoexposed as le
from tests.test_ownsp import _files


def _made(seed, exposed=0.0, unexposed=0.0, n=120000):
    r = np.random.default_rng(seed)
    bsp, lto, runs = np.exp(r.uniform(np.log(2.5), np.log(20), n)), r.random(n) < 0.12, r.integers(0, 30, n).astype(float)
    p = 0.97 / bsp * np.where(lto, np.where(runs > 5, 1 + exposed, 1 + unexposed), 1)
    k = np.arange(n) // 10
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[k % 8],
                day=np.array([f"{2016 + j % 9}-11-01" for j in range(n)], object), hurdle=r.random(n) < 0.8, bsp=bsp, won=r.random(n) < p, lto=lto, runs=runs, off=r.integers(5, 60, n).astype(float),
                cls=np.full(n, 8.0), region=np.where(k % 8 < 6, "GB", "IRE").astype(object))


def test_right_only_when_it_is_the_exposed_ones():
    t = le.report(_made(1, exposed=-0.2))
    assert "HARRY'S RULE: RIGHT" in t and "nan" not in t and "MORE than" not in t and ": more than luck" in t, t
    assert "2. unexposed ones don't: NO, they do too" in le.report(_made(2, -0.2, -0.35))
    assert sum("HARRY'S RULE: RIGHT" in le.report(_made(s)) for s in range(12)) <= 2


def test_a_low_strike_rate_for_everyone_isnt_held_against_them():
    x = _made(3)                                                     # every horse wins 3% less than its price says
    e = le.expected(x["bsp"], x["won"], ~x["lto"])
    assert abs(le.short(x, e, ~x["lto"])[0]) < 0.001 and abs((x["won"].sum() / (1 / x["bsp"]).sum()) - 0.97) < 0.03


def test_reads_the_real_tables(tmp_path):
    f, h = _files(tmp_path)
    for rid, day, reg, code, bsp in (("a", "2020-11-01", "GB", "H", 5.0), ("b", "2020-12-01", "IRE", "C", 5.0), ("summer", "2020-07-01", "GB", "H", 5.0), ("shut", "2025-01-02", "GB", "H", 5.0),
                                     ("big", "2020-11-02", "GB", "H", 40.0), ("fr", "2020-11-03", "FR", "H", 5.0)):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,'Hurdle',?)", (rid, day, day, reg))
        for k in range(3):
            f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won, lto_won, n_code, days_off, pos1) VALUES (?,?,?,'Ayr',?,1,?,?,?,?,20,?)",
                      (rid, f"h{k}", day, code, bsp, int(k == 0), int(k == 1), 4 + k, None if k == 2 else 1 if k == 1 else 5))
    f.commit()
    h.commit()
    import os
    old = os.environ.pop("BB_ALLYEAR", None)
    try:
        x = le.load(str(tmp_path / "history.sqlite"), tmp_path)
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    assert sorted(set(x["race"])) == ["a", "b"] and len(x["race"]) == 4 and list(x["lto"]) == [False, True] * 2 and x["hurdle"].sum() == 2     # a horse with no run yet is out
    assert "TOO FEW" in le.report(x)
