import json
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import livecheck, ownlive, ownsp, sharper as sh


def _made(spring=0.3, autumn=0.3, n=24000, seed=1):
    """SP moves a share of the way from the bookies' price to ours: 30% in 2025, and what we say in 2026."""
    r = np.random.default_rng(seed)
    k = np.arange(n) // 8
    day = np.array([("2025", "2026")[j % 2] + "-" + ("03-20", "04-15", "10-10", "11-20", "12-05", "12-27", "01-15")[j % 7] for j in k], object)
    best = np.exp(r.uniform(np.log(3), np.log(20), n))
    gap = r.normal(0, 0.35, n)
    share = np.where(np.char.startswith(day.astype(str), "2025"), 0.3, np.where(np.isin([d[5:7] for d in day], ("03", "04")), spring, autumn))
    sp = best / 0.87 * np.exp(-share * gap + r.normal(0, 0.3, n) + np.repeat(r.normal(0, 0.1, n // 8), 8))
    return dict(day=day, race=k.astype(str).astype(object), ours=best * np.exp(-gap), best=best, sp=sp, listed=k % 3 > 0, live=(day == "2026-12-27"))


def test_the_pull_comes_back_and_the_verdict():
    x = _made()
    p, g = sh.pull(x, np.ones(len(x["race"]), bool))
    assert abs(p - 0.3) < 0.03 and 0 < g < 0.05
    t = sh.report(x)
    assert "NOT SHRINKING" in t and "nan" not in t and "2026-12, the live days" in t and "2025-12:" in t and "PASSED" not in t
    assert "THE EDGE IS SHRINKING" in sh.report(_made(0.05, 0.05)) and "A WARNING" in sh.report(_made(0.3, 0.05)) and "NOT SHRINKING" in sh.report(_made(0.5, 0.5))
    assert "TOO FEW TO SAY" in sh.report({k: v[:400] for k, v in x.items()})
    assert sum("NOT SHRINKING" in sh.report(_made(n=8000, seed=s)) for s in range(12)) >= 11                         # luck alone doesn't cry wolf


def test_the_lean_is_taken_off():
    sp = np.exp(np.random.default_rng(1).uniform(1, 3, 500))
    assert sh.miss(sp * 0.8, sp) < 1e-9 and sh.miss(sp * np.where(np.arange(500) % 2, 1.2, 1 / 1.2), sp) > 0.15


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("UPDATE features SET cls = 9")
    f.commit()
    f.close()
    live = [dict(day="2026-12-27", race=f"L{k // 5}", region="GB" if k < 300 else "IRE", ours=5.0 + k % 5, px={"Coral": 6.0 + k % 4}, sp=6.0 + k % 3 if k % 50 else 0.0) for k in range(600)]
    monkeypatch.setattr(livecheck, "logged", lambda h: (live, {}))
    monkeypatch.setattr(sh, "classes", lambda db: {("2026-12-27", f"L{k}"): 9 if k < 30 else 7 for k in range(60)})
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--sharper"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "ARE THE BOOKIES GETTING SHARPER" in t and "2026-12, the live days: 441 horses" in t and "2026, GB Class 1-3: 147 horses" in t and t.rstrip().endswith("FINISHED"), t
    assert json.dumps(live) and not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
