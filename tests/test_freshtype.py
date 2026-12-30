import os
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import freshtype as ft
from tests.test_ownsp import _files


def _runs(days_rprs):
    return [(d, f"r{k}", False, r is not None, 5.0, r, 100) for k, (d, r) in enumerate(days_rprs)]


def test_typed_from_how_it_ran_and_only_from_before():
    fresh = _runs([("2019-01-01", 90), ("2019-10-01", 110), ("2019-10-20", 100), ("2019-11-10", 98), ("2020-10-01", 112), ("2020-10-20", 101),
                   ("2021-10-01", 111), ("2021-10-20", 100), ("2021-11-10", 99), ("2021-12-01", 99)])
    c = ft.career(fresh)
    assert [x[1] for x in c][:3] == [None, 273, 19] and [x[2] for x in c] == [0, 1, 2, 3, 1, 2, 1, 2, 3, 4]      # a first-ever run isn't a fresh one
    assert [x[3] for x in c] == [ft.FEW] * 6 + [ft.FRESH] * 4                                                    # two spells done before it is typed: never the spell it is in
    assert np.isclose(c[6][4], (11 + 11) / 2) and np.isnan(c[0][4])
    needs = ft.career(_runs([("2019-01-01", 90), ("2019-10-01", 90), ("2019-10-20", 100), ("2020-10-01", 92), ("2020-10-20", None), ("2020-11-05", 104), ("2021-10-01", 95)]))
    assert needs[-1][3] == ft.NEEDS and np.isclose(needs[-1][4], (-10 + 92 - (76 + 104) / 2) / 2)                # pulled up = 15lb below its usual (91)
    same = ft.career(_runs([("2019-01-01", 90), ("2019-10-01", 100), ("2019-10-20", 99), ("2020-10-01", 100), ("2020-10-20", 102), ("2021-10-01", 100)]))
    assert same[-1][3] == ft.NONE
    alone = ft.career(_runs([("2019-01-01", 90), ("2019-10-01", 100), ("2020-10-01", 100), ("2021-10-01", 100)]))
    assert alone[-1][3] == ft.FEW                                                                                # a fresh run with nothing after it tells us nothing


def _made(seed, ready=0.0, off=0.0, n=160000):
    r = np.random.default_rng(seed)
    bsp = np.exp(r.uniform(np.log(2.5), np.log(20), n))
    kind = np.array([ft.FRESH, ft.NEEDS, ft.NONE, ft.FEW], object)[r.choice(4, n, p=[0.1, 0.15, 0.35, 0.4])]
    fresh = r.random(n) < 0.3
    nth = np.where(fresh, 1, r.integers(2, 6, n)).astype(float)
    p = 0.97 / bsp * np.where(fresh & (kind == ft.FRESH), 1 + ready, 1) * np.where(fresh & (kind == ft.NEEDS), 1 - ready, 1) * np.where(np.isin(nth, (2, 3)) & (kind == ft.FRESH), 1 + off, 1)
    k = np.arange(n) // 10
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[k % 8],
                day=np.array([f"{2016 + j % 9}-11-01" for j in range(n)], object), hurdle=r.random(n) < 0.6, bsp=bsp, won=r.random(n) < p, off=np.where(fresh, r.integers(60, 400, n), r.integers(5, 59, n)).astype(float),
                nth=nth, kind=kind, gap=np.where(kind == ft.FEW, np.nan, r.normal(0, 6, n)), region=np.where(k % 8 < 6, "GB", "IRE").astype(object))


def test_right_only_when_the_type_tells():
    t = ft.report(_made(1, ready=0.2, off=-0.25))
    assert "HARRY'S IDEA: RIGHT" in t and "1. the type tells you who's ready first time back: YES" in t and "fall off second and third run back: YES" in t and "nan" not in t, t
    t = ft.report(_made(2, ready=0.2))
    assert "HARRY'S IDEA: RIGHT" in t and "fall off second and third run back: NO" in t
    assert sum("HARRY'S IDEA: RIGHT" in ft.report(_made(s, n=80000)) for s in range(10)) <= 1
    assert "TOO FEW TO JUDGE" in ft.report(_made(3, n=3000))


def _world(tmp_path):
    f, h = _files(tmp_path)
    days = [("a0", "2018-01-05", 90), ("a1", "2018-10-10", 110), ("a2", "2018-10-30", 100), ("a3", "2019-10-10", 111), ("a4", "2019-10-30", 100), ("a5", "2020-10-10", 110), ("a6", "2020-10-30", 100),
            ("s", "2020-07-01", 100), ("x", "2025-10-10", 100)]
    for rid, day, rpr in days:
        h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,'Hurdle',?)", (rid, day, day, "GB"))
        for horse in ("h", "g"):
            h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, rpr, rating) VALUES (?,?,2,0,3,?,100)", (rid, horse, rpr if horse == "h" else 100))
            f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won) VALUES (?,?,?,'Ayr','H',1,5,?)", (rid, horse, day, int(horse == "h")))
    f.commit()
    h.commit()


def test_reads_the_real_tables(tmp_path):
    _world(tmp_path)
    old = os.environ.pop("BB_ALLYEAR", None)
    try:
        x = ft.load(str(tmp_path / "history.sqlite"), tmp_path)
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    assert "x" not in x["race"] and "s" not in x["race"] and "a0" not in x["race"]                                  # 2025 shut, summer out, a first-ever run out
    got = {(r, k) for r, k, w in zip(x["race"], x["kind"], x["won"]) if w}
    assert ("a5", ft.FRESH) in got and ("a6", ft.FRESH) in got and ("a3", ft.FEW) in got                           # the summer run splits nothing here: it is 60+ days from both
    assert set(x["kind"][~x["won"]]) <= {ft.FEW, ft.NONE} and "TOO FEW" in ft.report(x)


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    _world(tmp_path)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--freshtype"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "WHO GOES WELL FRESH" in t and "JUDGED 1 · BACK FROM A BREAK" in t and t.rstrip().endswith("FINISHED"), t
