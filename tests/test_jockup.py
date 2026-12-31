import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import jockup as ju
from tests.test_nightintent import _made as _base
from tests.test_ownsp import _files


def test_twelve_months_only_and_nothing_from_today(tmp_path):
    _f, h = _files(tmp_path)
    n = 0

    def ride(day, horse, j, t, pos=5):
        nonlocal n
        n += 1
        h.execute("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'','Ayr','Hurdle','GB')", (f"r{n}", day))
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id, jockey_id) VALUES (?,?,?,0,?,?)", (f"r{n}", horse, pos, t, j))
        return f"r{n}", horse
    for k in range(40):
        ride("2020-12-01", f"a{k}", "good", "T" if k < 2 else "X", 1 if k < 10 else 5)      # 25%, two rides for T
        ride("2020-12-02", f"b{k}", "poor", "T", 1 if k < 2 else 5)                          # 5%
        ride("2019-01-01", f"c{k}", "good", "T", 1)                                          # over a year ago by then: all forgotten
    ride("2020-12-10", "h", "poor", "T")
    key = ride("2020-12-20", "h", "good", "T", 1)
    same = ride("2020-12-20", "b0", "poor", "T")
    h.commit()
    s = ju.signs(SimpleNamespace(db=h))
    changed, up, _place, forty, had = s[key]
    assert changed and np.isclose(up, 10 / 40 - 2 / 41) and forty == 2 and had == 43 and s[same][0] is False
    assert ("r1", "a0") not in s                                                             # a first run has no last jockey


def test_the_kinds():
    f = lambda *k: {a for a, b in ju.flags(k).items() if b}  # noqa: E731
    assert f(True, 0.05, 40, 2, 60) == {"quiet"} and f(True, 0.05, 40, 9, 60) == {"regular"} and f(True, 0.05, 5, 0, 60) == {"bigname"} and f(True, -0.05, 40, 0, 60) == {"rarenot", "down"}
    assert f(False, 0.0, 40, 0, 60) == {"same"} and f(True, np.nan, 40, 0, 60) == set() and f(True, 0.05, 40, 0, 5) == set() and f(True, 0.05, 0, 0, 60) == set()


def _made(seed, up=0.0):
    x, r = _base(seed, one=up), np.random.default_rng(seed + 50)
    x["quiet"] = x["one"]
    return x | {k: r.random(len(x["race"])) < 0.15 for k in ju.KINDS[1:]}


def test_the_verdict():
    y = _made(9)
    y["won"] = np.random.default_rng(1).random(len(y["bsp"])) < 1 / y["bsp"]
    t = ju.report(_made(1, 0.1), y)
    assert "REAL, but not a bet by itself" in t and "nan" not in t and "THE SAME AT SP, 2017-24" in t, t
    assert "REAL, AND A BET" in ju.report(_made(1, 0.5), {}) and sum("REAL" in ju.report(_made(s), {}) for s in range(12)) <= 1
    assert "TOO FEW TO JUDGE" in ju.report({k: v[:500] for k, v in _made(2).items()}, {})


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    f, h = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "history.sqlite")
    f.execute("UPDATE features SET cls = 8")
    races, horses = f.execute("SELECT DISTINCT race_id, date, course FROM features").fetchall(), f.execute("SELECT race_id, horse_id FROM features").fetchall()
    f.commit()
    h.execute("DELETE FROM races2")
    h.execute("DELETE FROM runs")
    h.executemany("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'',?,'Hurdle','GB')", races)
    h.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id, jockey_id) VALUES (?,?,3,0,'T',?)", [(r, x, f"j{x}") for r, x in horses])
    h.commit()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--jockup"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "A QUIET JOCKEY UPGRADE" in t and "same jockey as last time: " in t and "TOO FEW TO JUDGE" in t and "GB 2025" in t and "GB 2026" not in t and t.rstrip().endswith("FINISHED"), t
