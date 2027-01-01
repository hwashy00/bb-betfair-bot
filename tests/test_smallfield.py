import sys
from types import SimpleNamespace

import numpy as np

from bbbot import rulefour as rf
from bbbot import smallfield as sf
from tests.test_rulefour import _races


def _x(seed, small=0.0, out=0.0, n=3000):
    r = np.random.default_rng(seed)
    f, took = r.integers(5, 15, n).astype(float), np.exp(r.uniform(np.log(5), np.log(20), n))
    ours = took / r.uniform(1.25, 2, n)
    bsp = np.maximum(took / (1.2 + small * (f <= 7) + out * (ours > f)) * np.exp(r.normal(0, 0.3, n)), 1.02)
    return dict(n=f, ours=ours, took=took, paid=took, bsp=bsp, cut=np.zeros(n), won=r.random(n) < 1 / bsp, lost=np.zeros(n, bool), race=np.arange(n).astype(str).astype(object), ire=r.random(n) < 0.3,
                year=np.where(np.arange(n) % 2, "2025", "2026"))


def test_finds_a_hole_only_when_there_is_one():
    t = sf.report(_x(1, small=-0.35))
    assert "SMALL FIELDS: A HOLE - worth leaving out" in t and "nan" not in t and "From The Clouds" in t, t
    t = sf.report(_x(2, out=-0.15))
    assert "OUTSIDERS TO US AS WELL: A HOLE - worth a mark, but they still beat SP" in t
    assert sum("A HOLE" in sf.report(_x(s)) for s in range(30)) <= 3 and sf.report(_x(1, n=300)).count("TOO FEW TO JUDGE") >= 1


def test_runners_are_counted_as_they_were_at_6pm():
    races, ours, cuts = _races(600, edge=1.7)
    got, _w = rf.sized(races, {r: r in cuts for r in races})
    b = rf.bets(got, rf.Hole(got), ours, "GB")
    assert b and all(x["n"] == len(races[x["race"]]) + x["lost"] for x in b) and all(x["lost"] for x in b if x["race"] in cuts) and any(x["lost"] for x in b)


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    rows = []
    for y in (2025, 2026):
        races, ours, _c = _races(2500, seed=y, year=y, edge=1.7)
        got, _w = rf.sized(races)
        rows += rf.bets(got, rf.Hole(got), ours, "GB")
    monkeypatch.setattr(sf, "collect", lambda *_a: (rows, []))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--smallfield"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "RULE L'S LIST BY SIZE OF FIELD" in t and "WRITTEN DOWN BEFORE RUNNING" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
