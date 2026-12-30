import json
import os
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import fartrips as ft
from tests.test_ownsp import _files


def _made(seed, edge=0.0, one=0.0, n=150000):
    r = np.random.default_rng(seed)
    k = np.arange(n) // 10
    bsp = np.exp(r.uniform(np.log(2.5), np.log(60), n))
    yard = np.where(r.random(n) < 0.2, np.array([f"Yard {i}" for i in range(15)], object)[r.integers(0, 15, n)], "")
    miles = np.where(yard != "", r.uniform(5, 220, n), np.nan)
    p = 1.0 / bsp * np.where(miles >= ft.FAR, 1 + edge, 1) * np.where((miles >= ft.FAR) & (yard == "Yard 3"), 1 + one, 1)
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Perth", "Kelso"], object)[k % 8],
                day=np.array([f"{2016 + j % 9}-11-{1 + j % 28:02d}" for j in k], object), hcap=r.random(n) < 0.6, bsp=bsp, won=r.random(n) < p, yard=yard.astype(object), miles=miles)


def test_the_verdicts():
    t = ft.report(_made(1, 0.4))
    assert "pay when they travel: YES" in t and "nan" not in t and "at least one winner a trip on average: NO" in t, t
    assert sum("pay when they travel: YES" in ft.report(_made(s)) for s in range(10)) <= 1
    t = ft.report(_made(2, one=0.9))
    assert "Yard 3" in t.split("worth a look in 2025: ")[1] and "pay when they travel: NO" in t
    assert "TOO FEW TO JUDGE" in ft.report(_made(3, n=2000))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    f, h = _files(tmp_path)
    h.execute("CREATE TABLE geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.executemany("INSERT INTO geo VALUES (?,?,?)", [("Ditcheat", 51.1, -2.5), ("Ayr", 55.46, -4.6), ("Taunton", 51.0, -3.1)])
    h.execute("INSERT INTO cards VALUES ('c','2024-01-01',?)", (zlib.compress(json.dumps(dict(runners=[dict(trainer_id="p", trainer="P Nicholls", trainer_location="Ditcheat, Somerset")])).encode()),))
    for y in range(2015, 2026):
        for d in range(1, 21):
            for c, reg in (("Ayr", "GB"), ("Taunton", "GB"), ("Cork", "IRE")):
                day, rid = f"{y}-11-{d:02d}", f"{y}{d}{c}"
                h.execute("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'',?,'Hurdle',?)", (rid, day, c, reg))
                for x, tid, pos in ((("p1", "p", 1 if d % 2 else 3), ("p2", "p", 4), ("g", "gone", 2 if d % 2 else 1)) if reg == "GB" else (("w1", "willie", 1), ("w2", "willie", 2))):
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id) VALUES (?,?,?,0,?)", (rid, x, pos, tid))
                    f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won) VALUES (?,?,?,?,'H',1,5,?)", (rid, x, day, c, int(pos == 1)))
    f.commit()
    h.commit()
    assert set(ft.top(h)["2016"]) == {"p", "gone"} and "2015" not in ft.top(h)                          # the Irish yard has more winners but isn't UK; judged on the year before
    old = os.environ.pop("BB_ALLYEAR", None)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--fartrips"])
    try:
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    t = capsys.readouterr().out
    assert "  P Nicholls: 360 runners" in t and "180 trips, 2.0 sent, 0.50 winners a trip · at least one winner on 50% of trips" in t and "the same yards, under 3 hours: 360 runners" in t, t
    assert "1 yards that made it have no address" in t and t.rstrip().endswith("FINISHED")
