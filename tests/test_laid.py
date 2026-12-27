import sqlite3

import numpy as np

from bbbot import laid, ownlive, ownsp, steam
from tests.test_snipe import _world


def _made(seed, flag=0.0, by_gap=0.0, n=1500):
    r = np.random.default_rng(seed)
    ours, over = np.exp(r.uniform(np.log(3), np.log(14), n)), 1.25 * np.exp(r.exponential(0.15, n))
    main = np.minimum(ours * over, 21.0)
    over = main / ours
    six = main * np.exp(r.normal(-0.12, 0.12, n))                    # bigger at the bookies = usually bigger on Betfair too
    red = 1 + (six - 1) * 0.98 >= 1.25 * ours
    sp = main / (1.2 + flag * red + by_gap * np.log(over / 1.25)) * np.exp(r.normal(0, 0.35, n))
    k = np.arange(n) // 2
    x = dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[k % 8], day=np.full(n, "2025-11-01", object),
             region=np.where(k % 8 < 6, "GB", "IRE").astype(object), ours=ours, bookie=main, bsp=sp, won=r.random(n) < 1 / sp, six=six, any=six, big=six, main=main)
    x["main"][::10] = np.nan                                         # not a bet: never counted
    return x


def test_passes_only_for_a_real_red_flag():
    t = laid.report(_made(1, -0.25), "x")
    assert t.endswith("red flag: PASSED") and "1350 bets" in t and "nan" not in t, t
    assert sum(laid.report(_made(s), "x").endswith("PASSED") for s in range(20)) <= 2
    assert laid.report(_made(2, 0.25), "x").endswith("FAILED")       # Betfair agreeing is a good sign: not a red flag


def test_the_size_of_the_gap_isnt_mistaken_for_a_flag():
    x = _made(3, 0.0, -0.8, 6000)                                    # bigger gaps do worse; Betfair says nothing
    b = ~np.isnan(x["main"])
    v, ex = x["main"][b] / x["bsp"][b] - 1, 1 + (x["six"][b] - 1) * 0.98
    red = ex >= 1.25 * x["ours"][b]
    g, gt = laid.flag_gap(v, red, x["main"][b], x["main"][b] / x["ours"][b], x["race"][b])
    assert v[red].mean() < v[~red].mean() - 0.05 and abs(g) < 1.5 * gt


def test_runs_on_the_real_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    p = str(tmp_path / "history.sqlite")
    t = laid.run(p, tmp_path)
    assert "RED FLAG: Betfair 25%+ above our price too (n" in t and "TOO FEW TO JUDGE" in t      # every bet there is on Betfair too
    assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in laid.run(p, tmp_path)
