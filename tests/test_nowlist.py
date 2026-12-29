import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import nowlist as nl, ownlive, ownsp


def _made(n=8000):
    r = np.random.default_rng(5)
    ours = np.exp(r.uniform(np.log(3), np.log(12), n))
    main = ours * 1.4
    k = np.arange(n) // 4
    region = np.where(k % 5 == 0, "IRE", "GB").astype(object)
    cls = np.where(region == "IRE", np.nan, np.array([9.0, 8.0, 7.0, 6.0])[k % 4])
    red = r.random(n) < 0.25
    six = np.where(red, main * 1.05, main * 0.7)
    good = (np.isin(cls, (8.0, 9.0)) | (region == "IRE")) & ~red
    sp = main / np.where(good, 1.3, 1.0) * np.exp(r.normal(0, 0.05, n))
    x = dict(race=k.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), course=np.full(n, "Ayr", object),
             day=np.array([f"{2025 + (j % 2)}-{(3, 4, 10, 11, 12)[j % 5]:02d}-{1 + j % 27:02d}" for j in k], object), region=region, ours=ours, bookie=main, bsp=sp,
             won=r.random(n) < 1 / sp, six=six, any=six, big=six, main=main.copy(), cls=cls)
    x["main"][::10] = np.nan
    return x


def test_the_two_together():
    t = nl.report(_made())
    def worth(lab, year):
        ln = [u for u in t.split(f"\n{year}\n")[1].split("\n") if lab in u][0]
        return float(ln.split("worth ")[1].split("%")[0])
    for y in (2025, 2026):
        assert 28 < worth("THE LIST AS IT NOW RUNS", y) < 32 and -2 < worth("everything it leaves out", y) < 2
        assert 28 < worth("Class 4-5, clear", y) < 32 and -3 < worth("Class 4-5, ⚠️", y) < 3 and -3 < worth("Class 1-3, clear", y) < 3 and 26 < worth("  clear", y) < 34
    assert "TO LOOK AT ONLY" in t and "bets a day on the list: " in t and "autumn 2026 (to 11 December): " in t and "nan" not in t and "PASSED" not in t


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
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--nowlist"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "\n2025\n" in t and "\n2026\n" in t and "Class 4-5, ⚠️: " in t and "Class 1-3, ⚠️: " in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
