import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import noground as ng, ownlive, ownsp
from tests.test_ownsp import _world as _figures


def test_hidden_really_is_hidden():
    d, r = _figures(races=900)
    g = [ownsp.BASE.index(c) for c in ng.GROUND]
    d["X"][:, g] = r.normal(size=(len(d["X"]), len(g)))
    d["bsp"] = 1 / ownsp.share(np.log(1 / d["bsp"]) + 0.6 * d["X"][:, ownsp.BASE.index("go_w")], d["ids"])      # the ground matters
    blind, known = ownsp.fit(ng.hide(d), 80), ownsp.fit(d, 80)
    assert not np.isnan(d["X"][:, g]).any() and np.isnan(ng.hide(d)["X"][:, g]).all()                              # the real figures are left alone
    other = dict(d, X=d["X"].copy())
    other["X"][:, g] += 3 * r.normal(size=(len(d["X"]), len(g)))
    assert np.array_equal(ownsp.apply(blind, ng.hide(d)), ownsp.apply(blind, ng.hide(other)))                      # another ground, same price
    assert not np.allclose(ownsp.apply(known, d), ownsp.apply(known, other))
    err = lambda m, x: np.abs(np.log(ownsp.apply(m, x) / d["bsp"])).mean()  # noqa: E731
    assert err(known, d) < err(blind, ng.hide(d)) and np.isfinite(ownsp.apply(blind, ng.hide(d))).all()


def _rows(worth, n=900, seed=0, first=0):
    r, out = np.random.default_rng(seed), []
    for k in range(first, first + n):
        sp = float(np.exp(r.uniform(np.log(3), np.log(15))))
        out.append(dict(race=f"r{k // 2}", horse=f"h{k}", day=f"{2025 + (k // 2) % 2}-11-01", region="GB" if k % 10 < 8 else "IRE", paid=sp * (1 + worth + r.normal(0, 0.2)), bsp=sp, won=r.random() < 1 / sp))
    return out


def test_the_verdict():
    a = _rows(0.2)
    t = ng.report(a, _rows(0.18, seed=1, first=300), list(np.linspace(-0.2, 0.2, 100)))
    assert "YES, IT HOLDS WITHOUT IT" in t and "nan" not in t and "PASSED" not in t and "over 10% on 50% of them" in t, t
    assert "bets both ways: 600 bets" in t and "bets only when it knew the ground: 300 bets" in t and "bets only when it didn't: 300 bets" in t
    assert "NO, IT NEEDED THE GROUND" in ng.report(a, _rows(0.06, seed=1), [0.1]) and "NO, IT NEEDED THE GROUND" in ng.report(a, _rows(0.0, seed=1), [0.1])
    assert "TOO FEW TO SAY" in ng.report(a, _rows(0.2, 40), [0.1])


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    seen = []
    monkeypatch.setattr(ownlive, "model", lambda *_a: {"live": 1})
    monkeypatch.setattr(ownsp, "fit", lambda d, *_a: seen.append(len(d["race"])) or {"bare": 1})

    def apply(mo, d):
        g = d["X"][:, [ownsp.BASE.index(c) for c in ng.GROUND]]
        assert np.isnan(g).all() if "bare" in mo else (g[:, 0] == 2).all()
        return d["X"][:, ownsp.BASE.index("age")].astype(float) * (1.02 if "bare" in mo else 1)
    monkeypatch.setattr(ownsp, "apply", apply)
    _world(tmp_path, 10.0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("UPDATE features SET cls = 9, going5 = 2")
    f.commit()
    f.close()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--noground"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert len(seen) == 1 and "\n2025\n" in t and "\n2026\n" in t and "NO GROUND AT ALL: 433 bets" in t and "kept 100% of it" in t and t.rstrip().endswith("FINISHED"), t
    assert not list(tmp_path.glob("*.json")) and not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
