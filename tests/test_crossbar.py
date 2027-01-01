import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import crossbar as cb


def _run(day, rid, pos, ovr=0.0, c="H"):
    return (day, rid, c, pos, ovr)


def test_only_what_was_known_the_night_before():
    runs = {"us": [_run("2025-10-01", "a", 5, 20.0), _run("2025-11-01", "b", 2, 3.0)], "star": [_run("2025-11-01", "b", 1), _run("2025-11-20", "c", 5, 2.5)]}
    first = {"b": ("star", False, 3.0)}
    f = lambda day="2025-12-01", runs=runs, first=first: cb.crossbar("us", day, runs, first)  # noqa: E731
    assert f() == dict(n=2, off=30, btn=3.0, season=False, ever=False, ran=True, hot=True)                     # 5th, but beaten 2½ lengths: it ran well
    assert f("2025-11-20")["ran"] is False and f("2025-11-20")["hot"] is False                                # the same day isn't known yet
    assert f(runs=runs | {"star": [runs["star"][0], _run("2025-11-20", "c", 8, 30.0)]})["hot"] is False
    assert f(runs=runs | {"star": [runs["star"][0], _run("2025-11-20", "c", None)]}) | dict(hot=0, ran=0) == f() | dict(hot=0, ran=0)
    assert f(first={"b": ("star", True, 3.0)})["btn"] == 0.0                                                  # won easily: measured from the 2nd
    assert f(runs=runs | {"us": [*runs["us"], _run("2025-11-25", "z", 4, 9.0)]}) is None                        # that wasn't its last run
    assert f(runs=runs | {"us": [*runs["us"], _run("2025-11-25", "z", 2, 1.0, "F")]}) is None                   # last time was on the Flat
    w = lambda d, c="H": f(runs=runs | {"us": [_run(d, "w", 1, 0.0, c), *runs["us"]]})  # noqa: E731
    assert (w("2025-05-02")["season"], w("2025-04-20")["season"], w("2025-04-20")["ever"], w("2025-05-02", "B")["ever"]) == (True, False, True, False)
    assert cb.season_start("2026-04-10") == "2025-05-01" and cb.season_start("2025-10-10") == "2025-05-01"


def _x(seed, up=0.0, both=False, n=14000, share=0.05):
    r = np.random.default_rng(seed)
    k, took, hit = np.arange(n) // 10, np.exp(r.uniform(np.log(3), np.log(20), n)), r.random(n) < share
    hot = hit & (r.random(n) < 0.6)
    bsp = np.maximum(took * np.exp(r.normal(0.1, 0.3, n)) / np.where(hot | (hit & both), 1 + up, 1), 1.02)
    return dict(race=k.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Cork", "Hexham", "Perth", "Navan"], object)[k % 8], day=np.full(n, "2025-11-01", object),
                ire=np.isin(k % 8, (4, 7)), low=r.random(n) < 0.6, took=took, paid=took, bsp=bsp, won=r.random(n) < 1 / bsp, cut=np.zeros(n), lost=np.zeros(n, bool), n=np.where(hit, 5.0, 99.0), off=np.full(n, 20.0),
                btn=np.where(hit, 3.0, 99.0), season=hit & (r.random(n) < 0.15), ever=hit & (r.random(n) < 0.4), ran=hit, hot=hot)


def _say(x):
    s, n = cb.choose(x)
    return cb.report(x, 2025, s, n)


def test_what_passes():
    t = _say(_x(1, 0.4))
    assert "REAL, AND A BET - next, 2026, once" in t and "Is it the hot form? YES" in t and "nan" not in t and "<- used" in t, t
    t = _say(_x(2, 0.4, both=True))
    assert "REAL" in t.split("VERDICT")[1] and "Is it the hot form? NOT SHOWN" in t                            # any lightly raced placed horse did it
    assert sum("REAL" in _say(_x(s)).split("VERDICT")[1] for s in range(30)) <= 2 and "TOO FEW TO JUDGE" in _say(_x(3, n=3000))


def test_loosened_by_count_alone():
    x = _x(4)
    assert cb.choose(x)[0] == 0
    x["n"] = np.where(x["n"] == 5, 11.0, x["n"])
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
