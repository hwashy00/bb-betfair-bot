import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import crossbar as cb


def _db(races, runs):
    from bbbot.factors import SCHEMA
    h = sqlite3.connect(":memory:")
    for s in SCHEMA:
        h.execute(s)
    h.executemany("INSERT INTO races2 (race_id, date, type, region, cls) VALUES (?,?,?,'GB',?)", [(r, d, t, c) for r, d, t, c in races])
    h.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, easy) VALUES (?,?,?,?,?,?)", [(r, x, p, int(p is None), o, e) for r, x, p, o, e in runs])
    return h


# Soldier's Leap as it stood the night before Windsor, and the same with bits changed
RACES = [("wor", "2026-10-21", "Chase", "Class 4"), ("wa1", "2026-11-11", "Chase", "Class 4"), ("utt", "2026-12-04", "Chase", "Class 4"), ("wa2", "2026-12-10", "Chase", "Class 4"), ("che", "2026-12-28", "Chase", "Class 4"),
         ("hun", "2026-02-05", "Hurdle", "Class 1"), ("win", "2027-01-01", "Chase", "Class 4")]
RUNS = [("wor", "albie", 1, 0, 0), ("wor", "modus", 2, 2.75, 0), ("wor", "kelijoe", 3, 5.5, 0), ("wor", "kool", 6, 30.0, 0), ("wa1", "fresh", 1, 0, 0), ("wa1", "leap", 2, 0.5, 0), ("utt", "kelijoe", 1, 0, 0), ("wa2", "modus", 1, 0, 0),
        ("wa2", "leap", 2, 1.25, 0), ("che", "albie", 1, 0, 0), ("hun", "fresh", 5, 20.0, 0), ("win", "leap", 1, 0, 0)]


def _look(races=RACES, runs=RUNS, day="2027-01-01", horse="leap"):
    return cb.crossbar(horse, day, cb.Form(_db(races, runs), [dict(horse=horse, day=day)]))


def test_soldiers_leap():
    assert _look() == dict(off=22, btn=1.25, season=False, ever=False, twice=True, hot=True, tight=True, tried=False, since=False)
    a = _look(day="2026-12-01", races=RACES)                                                                 # after the first 2nd: Fresh Perspective, highly tried, hasn't run since
    assert a["tried"] and not a["since"] and not a["hot"] and a["btn"] == 0.5 and not a["twice"]


def test_only_what_was_known_the_night_before():
    cut = lambda *gone: [r for r in RUNS if (r[0], r[1]) not in gone]  # noqa: E731
    assert not _look(runs=cut(("utt", "kelijoe"), ("che", "albie")))["hot"]                                   # nothing it ran against has won since
    late = [(r, "2027-01-01" if r in ("utt", "che") else d, t, c) for r, d, t, c in RACES]
    assert not _look(races=late)["hot"]                                                                       # winning the same day isn't known yet
    far = [(r, h, p, 30.0 if (r, h) == ("wor", "modus") else 31.0 if (r, h) == ("wor", "kelijoe") else o, e) for r, h, p, o, e in RUNS]
    assert _look(runs=far)["hot"] and not _look(runs=[x for x in far if x[:2] != ("utt", "kelijoe")])["hot"]   # beat Kelijoe; but 30 lengths behind Albie isn't close
    x = _look(races=[*RACES, ("nxt", "2026-12-20", "Chase", "Class 4")], runs=[*RUNS, ("nxt", "modus", 5, 2.5, 0)])
    assert x["since"] and not _look(races=[*RACES, ("nxt", "2026-12-20", "Chase", "Class 4")], runs=[*RUNS, ("nxt", "modus", None, None, 0)])["since"]
    assert _look(runs=[(r, h, p, o, int((r, h) == ("wa2", "modus"))) for r, h, p, o, e in RUNS])["btn"] == 0.0   # won easily: measured from the 2nd
    w = lambda d, t="Hurdle": _look(races=[*RACES, ("old", d, t, "Class 4")], runs=[*RUNS, ("old", "leap", 1, 0, 0)])  # noqa: E731
    assert (w("2026-05-02")["season"], w("2026-04-20")["season"], w("2026-04-20")["ever"], w("2026-05-02", "NH Flat")["ever"]) == (True, False, True, False)
    assert _look(races=[*RACES, ("z", "2026-12-20", "Flat", "Class 4")], runs=[*RUNS, ("z", "leap", 2, 1.0, 0)]) == cb.BLANK          # last time was on the Flat
    own = [(r, d, t, "Class 1" if r == "wa2" else c) for r, d, t, c in RACES]
    assert not _look(races=own)["tried"]                                                                      # the race they met in doesn't count as highly tried


def _x(seed, up=0.0, both=False, n=14000, share=0.05):
    r = np.random.default_rng(seed)
    k, took, hit = np.arange(n) // 10, np.exp(r.uniform(np.log(3), np.log(20), n)), r.random(n) < share
    hot = hit & (r.random(n) < 0.6)
    bsp = np.maximum(took * np.exp(r.normal(0.1, 0.3, n)) / np.where(hot | (hit & both), 1 + up, 1), 1.02)
    return dict(race=k.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Cork", "Hexham", "Perth", "Navan"], object)[k % 8], day=np.full(n, "2025-11-01", object),
                ire=np.isin(k % 8, (4, 7)), low=r.random(n) < 0.6, took=took, paid=took, bsp=bsp, won=r.random(n) < 1 / bsp, cut=np.zeros(n), lost=np.zeros(n, bool), off=np.full(n, 20.0),
                btn=np.where(hit, 3.0, 99.0), season=hit & (r.random(n) < 0.15), ever=hit & (r.random(n) < 0.4), twice=hit & (r.random(n) < 0.3),
                hot=hot & (k % 3 > 0), tight=hot & (k % 3 > 1), tried=hot & (k % 3 == 0), since=hot & (k % 2 == 0))


def _say(x):
    s, n = cb.choose(x)
    return cb.report(x, 2025, s, n)


def test_what_passes():
    t = _say(_x(1, 0.4))
    assert "REAL, AND A BET - next, 2026, once" in t and "Is it the better horse? YES" in t and "nan" not in t and "<- used" in t, t
    t = _say(_x(2, 0.4, both=True))
    assert "REAL" in t.split("VERDICT")[1] and "Is it the better horse? NOT SHOWN" in t                            # any horse just beaten did it
    assert sum("REAL" in _say(_x(s)).split("VERDICT")[1] for s in range(30)) <= 2 and "TOO FEW TO JUDGE" in _say(_x(3, n=3000))


def test_loosened_by_count_alone():
    x = _x(4)
    assert cb.choose(x)[0] == 0
    x["btn"] = np.where(x["btn"] == 3, 7.0, x["btn"])
    assert cb.choose(x)[0] == 1
    y = x | dict(won=~x["won"], bsp=x["bsp"] * 3)
    assert cb.choose(y) == cb.choose(x)


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import steam
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    h = sqlite3.connect(tmp_path / "history.sqlite")
    have = {c[1] for c in h.execute("PRAGMA table_info(runs)")}
    for c in ("easy", "ovr"):
        if c not in have:
            h.execute(f"ALTER TABLE runs ADD COLUMN {c} REAL")
    h.execute("UPDATE runs SET ovr = (pos - 1) * 2.0, easy = 0")
    h.commit()
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--crossbar"])
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "HIT THE CROSSBAR" in t and "COUNTED FIRST" in t and "GB 2025" in t and "GB 2026" not in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    monkeypatch.setattr(steam, "FINAL", True)
    m.cmd_rules(cfg)
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "opened for the first time" in t and "DOES NOT COUNT" in t
