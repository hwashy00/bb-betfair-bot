import os
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import jockone as jo
from tests.test_ownsp import _files


def test_rides_in_order_and_the_first_one_flopped():
    bad, good = (7, 0, 30.0), (2, 0, 1.0)
    assert jo.rides([("14:00", "b", "y", *good), ("13:00", "a", "x", *bad)]) == [("a", "x", 2, 1, False), ("b", "y", 2, 2, True)]
    assert jo.rides([("13:00", "a", "x", *good), ("14:00", "b", "y", *bad)])[1][4] is False and jo.rides([("13:00", "a", "x", *bad)]) == [("a", "x", 1, 1, False)]


def _made(seed, one=0.0, two=0.0, n=160000):
    r = np.random.default_rng(seed)
    k = np.arange(n) // 10
    bsp = np.exp(r.uniform(np.log(2.5), np.log(50), n))
    rank, rides = r.integers(1, 121, n).astype(float), r.integers(1, 6, n).astype(float)
    nth, fl = np.ceil(r.random(n) * rides), r.random(n) < 0.5
    fl &= nth > 1
    mid = (rank > 20) & (rank <= 80)
    p = 1.0 / bsp * np.where(mid & (rides == 1), 1 + one, 1) * np.where(mid & (rides == 2) & fl, 1 + two, 1)
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Perth", "Kelso"], object)[k % 8], day=np.array([f"{2016 + j % 9}-11-01" for j in k], object),
                hcap=r.random(n) < 0.6, bsp=bsp, won=r.random(n) < p, cls=7.0 + k % 3, rank=rank, rides=rides, nth=nth, flopped=fl, share=r.random(n) * 0.08, yard=r.integers(0, 20, n).astype(float))


def test_each_is_judged_by_itself():
    t = jo.report(_made(1, one=0.25)).split("VERDICT")[1]
    assert "ONE RIDE: HE MEANS IT" in t and "BACK THE SECOND: NOT SHOWN" in t
    t = jo.report(_made(2, two=0.35))
    assert "ONE RIDE: NOT SHOWN" in t and "BACK THE SECOND: HE MEANS IT" in t and "nan" not in t
    assert sum("HE MEANS IT" in jo.report(_made(s)) for s in range(10)) <= 1 and "TOO FEW TO JUDGE" in jo.report(_made(3, n=900))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    f, h = _files(tmp_path)
    for y in range(2015, 2026):
        for d in range(1, 21):
            day = f"{y}-11-{d:02d}"
            for q in range(3):
                rid = f"{day}_{q}"
                h.execute("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,?,'Ayr','Hurdle','GB')", (rid, day, f"{day}T1{3 + q}:00:00"))
                field = [(f"top{i}", 1 if i == (d + q) % 20 else 2) for i in range(20)] + ([("mid_one", 5)] if q == 0 else []) + ([("mid_two", 9 if q == 1 else 3)] if q else [])
                for j, pos in field:
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, jockey_id, trainer_id) VALUES (?,?,?,0,?,?,'T')", (rid, j, pos, 4.0 * pos, j))
                    f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won, cls) VALUES (?,?,?,'Ayr','H',1,9,?,8)", (rid, j, day, int(pos == 1)))
    f.commit()
    h.commit()
    p = jo.ranks(h)
    assert p[("2016", "mid_one")] > 20 and p[("2016", "top3")] <= 20 and ("2015", "top3") not in p
    old = os.environ.pop("BB_ALLYEAR", None)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--jockone"])
    try:
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    t = capsys.readouterr().out
    one, two = t.split("JUDGED · ")[1:3]
    assert "MID-RANGE JOCKEYS: 180 rides" in one and "MID-RANGE JOCKEYS: 180 rides" in two and "mid-range, two rides, the first one: 180 rides" in two and "first ran well, the second: too few (n0)" in two, t      # 9 years of 20 days: 2025 shut
    assert t.rstrip().endswith("FINISHED")
