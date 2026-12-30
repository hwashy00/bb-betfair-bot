import json
import os
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import smalltrips as st
from tests.test_ownsp import _files


def _made(seed, edge=0.0, hot=0, n=150000):
    r = np.random.default_rng(seed)
    k = np.arange(n) // 10
    bsp = np.exp(r.uniform(np.log(2.5), np.log(50), n))
    t = r.integers(0, 200, n)
    size = np.where(t < 150, 10.0 + t % 90, 150.0)
    miles = r.uniform(5, 260, n)
    A = (size < 100) & (miles >= st.FAR)
    p = 1.0 / bsp * np.where(A, 1 + edge, 1) * np.where(A & (t < hot), 2.0, 1)
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Perth", "Kelso"], object)[k % 8],
                day=np.array([f"{2016 + j % 9}-11-{1 + j % 28:02d}" for j in k], object), hcap=r.random(n) < 0.6, bsp=bsp, won=r.random(n) < p, cls=7.0 + k % 3,
                tid=t.astype(str).astype(object), yard=np.array([f"Yard {i}" for i in t], object), size=size, miles=miles)


def test_the_verdict_and_the_count_of_hot_yards():
    t = st.report(_made(1, 0.25), "  note")
    assert "when they travel: YES" in t and "nan" not in t and "Class 5: " in t and "10 to 29 runners the year before" in t, t
    assert sum("when they travel: YES" in st.report(_made(s)) for s in range(8)) == 0 and "TOO FEW TO JUDGE" in st.report(_made(3, n=300))
    t = st.report(_made(1, 0.25), "", every=True)
    assert "ALL YARDS ON LONG TRIPS" in t and "0 to 9 runners the year before" in t and "100 to 199 runners the year before" in t and "nan" not in t
    n = lambda t: int(t.split("well above their prices: ")[1].split(",")[0])  # noqa: E731
    assert n(st.report(_made(2, hot=30))) > 25 and n(st.report(_made(2))) < 18 and "luck alone would give about 9" in st.report(_made(2))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    f, h = _files(tmp_path)
    h.execute("CREATE TABLE geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.executemany("INSERT INTO geo VALUES (?,?,?)", [("Ditcheat", 51.1, -2.5), ("Ayr", 55.46, -4.6)])
    h.execute("INSERT INTO cards VALUES ('c','2024-01-01',?)", (zlib.compress(json.dumps(dict(runners=[dict(trainer_id=t, trainer=t.title(), trainer_location="Ditcheat, Somerset") for t in ("small", "big")])).encode()),))
    for y in range(2015, 2026):
        for d in range(1, 21):
            for q in range(6):
                day, rid = f"{y}-11-{d:02d}", f"{y}_{d}_{q}"
                h.execute("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'','Ayr','Hurdle','GB')", (rid, day))
                for x, tid, pos in ((("s", "small", 1 if d % 4 == 0 else 3),) if q == 0 else ()) + (("b", "big", 2), ("n", "none", 4 if q == 0 and d % 4 == 0 else 1)):
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id) VALUES (?,?,?,0,?)", (rid, x, pos, tid))
                    f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won, cls) VALUES (?,?,?,'Ayr','H',1,5,?,?)", (rid, x, day, int(pos == 1), 6 if d == 20 else 8))
    f.commit()
    h.commit()
    assert st.sizes(h)[("2016", "small")] == 20 and st.sizes(h)[("2016", "big")] == 120
    old = os.environ.pop("BB_ALLYEAR", None)
    try:
        monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--allyards"])
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
        every = capsys.readouterr().out
        monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--smalltrips"])
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    t = capsys.readouterr().out
    assert "  SMALL YARDS, FAR: 171 runners" in t and "36 won" in t and "for 100% of small yards' 171 runners" in t and "bigger yards, far: 1026 runners" in t and "  Small: 171 runners" in t, t      # Class 2 days left out
    assert t.rstrip().endswith("FINISHED")
    assert "  ALL YARDS, FAR: 1197 runners" in every and "  small yards, far: 171 runners" in every and "on file for 54% of all 2223 runners" in every and "TOO FEW TO JUDGE" in every, every
