import json
import os
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import lastone as lo
from tests.test_ownsp import _files


def test_which_one_is_the_last_and_did_the_others_flop():
    bad, good, close, fell = (6, 0, 25.0), (2, 0, 1.0), (4, 0, 6.0), (None, 1, None)
    run = lambda *rs: lo.days_out([(f"1{3 + i}:00", f"r{i}", f"h{i}", *r) for i, r in enumerate(rs)])  # noqa: E731
    assert run(bad, fell, good) == [("r1", "h1", 3, False, True), ("r2", "h2", 3, True, True)]
    assert run(good, bad)[-1] == ("r1", "h1", 2, True, False) and run(close, bad)[-1][4] is False and run(bad, good, bad)[-1][4] is False
    assert run(bad) == [] and run(bad, bad, bad, bad) == [] and lo.days_out([("13:00", "a", "x", *bad), ("13:00", "a", "y", *bad)]) == []      # one, four, or two in the same race
    assert lo.days_out([("15:00", "late", "z", *good), ("13:00", "early", "y", *bad)]) == [("late", "z", 2, True, True)]
    assert not lo.flop(5, 0, None)                                              # beaten distance not on file: we can't say it flopped


def _made(seed, edge=0.0, n=120000):
    r = np.random.default_rng(seed)
    k = np.arange(n) // 10
    bsp = np.exp(r.uniform(np.log(2.5), np.log(20), n))
    sent = np.where(r.random(n) < 0.15, r.choice([2.0, 3.0], n), 0.0)
    miles, last, flopped = np.where(sent > 0, r.uniform(5, 300, n), np.nan), (sent > 0) & (r.random(n) < 0.7), (sent > 0) & (r.random(n) < 0.5)
    A = last & flopped & (miles >= lo.FAR)
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[k % 8], day=np.array([f"{2016 + j % 9}-11-01" for j in k], object),
                hcap=r.random(n) < 0.6, bsp=bsp, won=r.random(n) < 0.97 / bsp * np.where(A, 1 + edge, 1), miles=miles, sent=sent, last=last, flopped=flopped, p30=bsp * np.exp(r.normal(0, 0.1, n)))


def test_works_only_when_it_does():
    t = lo.report(_made(1, 0.35), "  note")
    assert "IT WORKS" in t and "nan" not in t and "30-min price against SP" in t and "by year: 2016" in t, t
    assert sum("IT WORKS" in lo.report(_made(s)) for s in range(12)) <= 1 and "NOT SHOWN" in lo.report(_made(3, -0.2)) and "TOO FEW TO JUDGE" in lo.report(_made(4, n=3000))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    f, h = _files(tmp_path)
    h.execute("CREATE TABLE geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.execute("CREATE TABLE bfhist (market_id TEXT, sel INTEGER, day TEXT, venue TEXT, off TEXT, name TEXT, bsp REAL, won INTEGER, p10am REAL, a10am REAL, p60 REAL, a60 REAL, p30 REAL, a30 REAL, p10 REAL, a10 REAL)")
    h.executemany("INSERT INTO geo VALUES (?,?,?)", [("Ditcheat", 51.1, -2.5), ("Ayr", 55.46, -4.6), ("Kilmarnock", 55.6, -4.5)])
    h.execute("INSERT INTO cards VALUES ('c','2024-01-01',?)", (zlib.compress(json.dumps(dict(runners=[dict(trainer_id="far", trainer_location="Ditcheat, Somerset"), dict(trainer_id="near", trainer_location="Kilmarnock")])).encode()),))
    for y in range(2016, 2026):
        for d in range(1, 21):
            day = f"{y}-11-{d:02d}"
            for i in range(3):
                rid = f"{day}_{i}"
                h.execute("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,?,'Ayr','Hurdle','GB')", (rid, day, f"{day}T1{3 + i}:00:00"))
                for tid, pos in (("far", 2 if i == 2 else 7), ("near", 1), ("gone", 3)):
                    x = f"{tid}{i}"
                    h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, trainer_id) VALUES (?,?,?,?,0,?,?)", (rid, x, f"Horse {x}", pos, 3.0 * pos, tid))
                    h.execute("INSERT INTO bfhist (day, venue, name, bsp, p30) VALUES (?,'Ayr',?,5,6)", (day, f"Horse {x}"))
                    f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won) VALUES (?,?,?,'Ayr','H',1,5,?)", (rid, x, day, int(pos == 1)))
    f.commit()
    h.commit()
    old = os.environ.pop("BB_ALLYEAR", None)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--lastone"])
    try:
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    finally:
        if old is not None:
            os.environ["BB_ALLYEAR"] = old
    t = capsys.readouterr().out
    assert "2 yards with an address" in t and "on file for 67% of 1620 runners" in t and "THE LAST ONE (n180)" in t and "30-min price against SP +20.0%" in t and "middle one of three after the first flopped (n180)" in t, t      # 2025 stays shut
    assert "under 50 miles, last one, earlier ones flopped: too few (n0)" in t and t.rstrip().endswith("FINISHED")
