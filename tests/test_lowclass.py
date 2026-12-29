import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import lowclass as lc, ownlive, ownsp, steam


def _made(seed, low_edge=1.2, high_edge=1.2, n=9000):
    r = np.random.default_rng(seed)
    ours = np.exp(r.uniform(np.log(3), np.log(14), n))
    best = np.minimum(ours * np.exp(r.normal(0.1, 0.25, n)), 30.0)
    took = np.where((best >= 1.25 * ours) & (best <= 21), best, 0.0)
    k = np.arange(n) // 6
    cls = np.array([9, 8, 9, 8, 7, 6, 5, 8, 9, 7], float)[k % 10]
    region = np.where(k % 9 == 0, "IRE", "GB").astype(object)
    cls[region == "IRE"] = np.nan
    edge = np.where(took > 0, np.where(cls >= 8, low_edge, high_edge), 0.87)
    sp = best / edge * np.exp(r.normal(0, 0.35, n))
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Kelso"], object)[k % 7],
                day=np.array([f"2025-11-{1 + j % 28:02d}" for j in k], object), region=region, cls=cls, ours=ours, best=best, took=took, sp=sp, won=r.random(n) < 1 / sp)


def test_passes_only_when_the_low_classes_are_really_better():
    t = lc.report(_made(1, 1.3, 1.0), "x")
    assert t.endswith("CLASS 4-5 ONLY: PASSED") and "1. Class 4-5 bets beat SP on both halves: YES" in t and "nan" not in t and "Ireland (no classes) (n" in t, t
    same = [lc.report(_made(s), "x") for s in range(12)]
    assert sum(u.endswith("PASSED") for u in same) <= 1 and all("beat SP on both halves: YES" in u for u in same)       # both good: no reason to drop Class 1-3
    assert lc.report(_made(2, 1.0, 1.3), "x").endswith("FAILED")
    assert "TOO FEW TO JUDGE" in lc.report(_made(3, 1.3, 1.0, 1500), "x") and "Class 4-5 bets a day, GB: " in t and "Class 3 (n" in t


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("UPDATE features SET cls = CASE WHEN substr(race_id, -1) IN ('1','2','3') THEN 7 ELSE 9 END")
    f.commit()
    f.close()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--lowclass"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "CLASS 4 AND 5 (n" in t and "CLASS 1 TO 3 (n" in t and "0 with no class on file" in t and "Class 3 (n" in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    assert "opened for the first time" in capsys.readouterr().out
