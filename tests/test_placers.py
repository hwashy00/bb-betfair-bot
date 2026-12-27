import sqlite3

import numpy as np

from bbbot import placers as pl, steam
from tests.test_ownsp import _files


def test_terms_and_records():
    assert [pl.terms(n)[0] for n in (4, 5, 7, 8, 11, 12, 15, 16, 24)] == [0, 2, 2, 3, 3, 3, 3, 4, 4]
    assert pl.record([1, 99, 7, 1, 8]) == (True, False) and pl.record([2, 3, 2, 5, 1]) == (False, True)
    assert pl.record([1, 9, 9, 9]) == (False, False) and pl.record([1, 2, 9, 9, 9]) == (False, False)      # too few runs · one of each
    assert pl.record([2, 2, 2, 1, 9, 9, 9, 9, 9, 1, 9]) == (True, False)                                    # only the last eight count


def test_expected_is_the_same_price_and_field():
    bsp, field, y = np.array([3.0] * 100 + [20.0] * 100), np.full(200, 8), np.array([1, 0] * 50 + [1] + [0] * 99, float)
    e = pl.expected(bsp, field, y, bands=2)
    assert np.allclose(e[:100], 0.5) and np.allclose(e[100:], 0.01)


def _made(seed, true):
    r = np.random.default_rng(seed)
    n = 40000
    bsp, field = np.exp(r.uniform(np.log(3), np.log(30), n)), r.integers(6, 17, n)
    sort = np.column_stack([r.random(n) < 0.15, r.random(n) < 0.15, r.random(n) < 0.15])
    pw = 1 / bsp
    pp = np.minimum(pw + (1 - pw) * 2.2 / field * np.minimum(1, 12 / bsp), 0.95)
    if true:
        pp = np.maximum(pp * (1 - 0.12 * sort[:, 0] - 0.12 * sort[:, 1] + 0.12 * sort[:, 2]), pw)
    u = r.random(n)
    race = (np.arange(n) // 10).astype(str).astype(object)
    return dict(race=race, course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[(np.arange(n) // 10) % 8],
                day=np.array([f"{2016 + k % 10}-11-01" for k in range(n)], object), field=field.astype(float), bsp=bsp, won=u < pw, placed=u < pp, share=np.full(n, 0.2), sort=sort)


def test_says_yes_only_when_it_is_so():
    t = pl.report(_made(1, True), "2016-25")
    assert t.split("JUDGED")[1].count("YES - placed") == 3 and "2021-25" in t and "nan" not in t
    got = sum(pl.report(_made(s, False), "2016-25").split("JUDGED")[1].count("YES") for s in range(10))
    assert got <= 2


def test_reads_the_real_tables(tmp_path, monkeypatch):
    f, h = _files(tmp_path)
    monkeypatch.setattr(pl, "ENOUGH", 5)
    for k in range(60):
        for j, (day, ps) in enumerate((("2024-10-01", None), ("2024-11-01", None), ("2024-12-01", None), ("2025-01-01", None), ("2025-02-01", None), ("2025-03-01", "today"))):
            rid = f"r{k}_{j}"
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle','GB',1,?)", (rid, day, day, ["Ayr", "Taunton", "Exeter", "Hexham"][k % 4]))
            for i in range(8):
                pos = i + 1 if i > 1 else (2 if i == 1 else 1 if j % 2 else 9)
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr) VALUES (?,?,?,0,?)", (rid, f"h{k}_{i}", pos, pos))
                if ps:
                    f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, field, rating, days_off) VALUES (?,?,?,?,'H',1,8,8,100,28)", (rid, f"h{k}_{i}", day, ["Ayr", "Taunton", "Exeter", "Hexham"][k % 4]))
    f.commit()
    h.commit()
    x = pl.load(str(tmp_path / "history.sqlite"), tmp_path, "2016-01-01", "2026-01-01")
    assert len(x["race"]) == 480 and x["sort"][:, 1].sum() == 60 and x["sort"][:, 2].sum() == 120 and x["placed"].sum() == 60 * 3 + 0   # 1st, 2nd, 3rd
    t = pl.run(str(tmp_path / "history.sqlite"), tmp_path)
    assert "STEADY (120 runners)" in t and not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "Not enough" in pl.run(str(tmp_path / "history.sqlite"), tmp_path)
